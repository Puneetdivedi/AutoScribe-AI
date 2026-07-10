"""The autonomous agent: Plan -> Execute -> Reflect.

Workflow
--------
1. PLAN     : LLM converts the free-text request into a structured Plan
              (document type, title, assumptions, ordered task list).
2. EXECUTE  : For each task, generate that section's content. Per-task error
              handling means one bad section can't sink the whole document.
3. REFLECT  : (Mandatory improvement) The agent critiques its own draft and
              rewrites the flagged sections, feeding the specific critique back
              into the revision prompt so the fix is actually applied.

Every stage reports whether a real LLM served it, so the API can tell the caller
truthfully whether the document is LLM-authored or came from the offline
fallback generators (which keep the pipeline running when the LLM is down).
"""
from __future__ import annotations

import difflib
import logging
import re
from typing import Dict, List, Optional, Tuple

from .llm import complete, extract_json, llm_available
from .schemas import Plan, Task, TaskResult

logger = logging.getLogger("autoscribe.agent")

PLANNER_SYSTEM = (
    "You are an expert business analyst and document architect. "
    "You decompose a request into a clean, ordered plan for a single polished "
    "business document. You always respond with STRICT JSON, no prose."
)

PLANNER_PROMPT = """Analyse this request and produce an execution plan for ONE business document.

REQUEST:
{request}

Decide the most appropriate document type (proposal, meeting minutes, project plan,
business report, technical design, SOP, product specification, etc.).

If the request is ambiguous or missing information, MAKE reasonable assumptions and
list them explicitly — do not ask questions.

Respond with STRICT JSON only, matching this schema exactly:
{{
  "document_type": "<one of the types above>",
  "title": "<concise professional document title>",
  "audience": "<primary audience>",
  "assumptions": ["<assumption 1>", "<assumption 2>"],
  "tasks": [
    {{"id": 1, "title": "<short task name>", "description": "<what this section covers>", "section_heading": "<UNIQUE heading text>"}}
  ]
}}

Produce between 4 and 8 tasks. Each task becomes one section of the document.
Every section_heading MUST be unique."""

SECTION_SYSTEM = (
    "You are a senior business writer. You write clear, concrete, professional "
    "prose for a specific document section. No preamble, no headings — just the "
    "body text for the section."
)

SECTION_PROMPT = """Document title: {title}
Document type: {doc_type}
Audience: {audience}
Assumptions in play: {assumptions}

Write the body content for the section titled "{heading}".
Section intent: {description}

Guidance:
- 120-220 words, professional tone.
- Use short paragraphs. Where it helps, use "- " bullet lines.
- Use realistic mock data/figures where specifics are needed.
- Do NOT repeat the heading. Do NOT add other sections."""

REVISION_PROMPT = """You are revising ONE section of a business document to fix a specific
problem an editor found. Apply the fix directly.

Document title: {title}
Document type: {doc_type}
Audience: {audience}
Assumptions in play: {assumptions}

Section heading: "{heading}"
Section intent: {description}

EDITOR FEEDBACK to address:
{feedback}

CURRENT DRAFT of this section:
{current}

Rewrite the section body so it directly resolves the editor's feedback while staying
consistent with the rest of the document. Keep 120-220 words, professional tone, short
paragraphs, and "- " bullet lines where useful. Do NOT repeat the heading. Output ONLY
the revised body text."""

REFLECTION_SYSTEM = (
    "You are a meticulous editor performing quality control on a business document. "
    "You respond with STRICT JSON only."
)

REFLECTION_PROMPT = """Review this draft document for completeness, consistency and professionalism.

TITLE: {title}
TYPE: {doc_type}

DRAFT SECTIONS (each starts with '## <heading>'):
{draft}

Identify up to 3 concrete weaknesses (gaps, vague claims, missing specifics,
inconsistencies). For each, name the section heading to fix and describe the fix.

Respond with STRICT JSON only:
{{
  "issues": [
    {{"section": "<exact section heading from the draft>", "issue": "<what is wrong and how to fix it>"}}
  ]
}}
If the draft is already strong, return {{"issues": []}}."""


# --------------------------------------------------------------------------- #
# Step 1 — PLAN
# --------------------------------------------------------------------------- #
def build_plan(request: str) -> Tuple[Plan, bool]:
    """Return (plan, used_llm). used_llm is True only if the LLM's plan was used."""
    result = complete(PLANNER_PROMPT.format(request=request), system=PLANNER_SYSTEM, temperature=0.3)
    data = extract_json(result.text) if result.used_llm else None

    if data:
        try:
            tasks: List[Task] = []
            seen: set = set()
            for i, t in enumerate(data.get("tasks", [])):
                heading = str(t.get("section_heading", t.get("title", f"Section {i + 1}"))).strip()
                heading = _unique_heading(heading or f"Section {i + 1}", seen)
                tasks.append(
                    Task(
                        id=int(t.get("id", i + 1)),
                        title=str(t.get("title", f"Section {i + 1}")),
                        description=str(t.get("description", "")),
                        section_heading=heading,
                    )
                )
            if tasks:
                plan = Plan(
                    document_type=str(data.get("document_type", "business report")),
                    title=str(data.get("title", "Business Document")),
                    audience=str(data.get("audience", "General business stakeholders")),
                    assumptions=[str(a) for a in data.get("assumptions", [])],
                    tasks=tasks,
                )
                return plan, True
        except Exception as err:  # malformed plan -> fall back
            logger.warning("plan parse failed, using fallback plan: %s", err)

    return _fallback_plan(request), False


def _unique_heading(heading: str, seen: set) -> str:
    """Ensure heading uniqueness so sections can't collide in the {heading: body} map."""
    base = heading
    n = 2
    while heading.lower() in seen:
        heading = f"{base} ({n})"
        n += 1
    seen.add(heading.lower())
    return heading


def _fallback_plan(request: str) -> Plan:
    """Deterministic plan used when the LLM is unavailable or returns junk."""
    headings = [
        ("Executive Summary", "High-level overview of purpose, scope and key outcomes."),
        ("Background & Context", "The situation, drivers and relevant background."),
        ("Objectives & Scope", "What this document aims to achieve and its boundaries."),
        ("Proposed Approach", "The plan of action, methodology or solution."),
        ("Timeline & Milestones", "Phases, milestones and indicative dates."),
        ("Risks & Assumptions", "Key risks, mitigations and assumptions made."),
        ("Next Steps & Recommendations", "Recommended actions and owners."),
    ]
    tasks = [
        Task(id=i + 1, title=h, description=d, section_heading=h)
        for i, (h, d) in enumerate(headings)
    ]
    return Plan(
        document_type="business report",
        title="Business Document: " + request[:60].strip().rstrip("."),
        audience="General business stakeholders",
        assumptions=[
            "The LLM was unavailable, so a standard business-report structure was applied.",
            "Mock figures are used where specific data was not provided.",
        ],
        tasks=tasks,
    )


# --------------------------------------------------------------------------- #
# Step 2 — EXECUTE
# --------------------------------------------------------------------------- #
def execute_tasks(plan: Plan) -> Tuple[Dict[str, str], List[TaskResult], bool]:
    """Return (sections, results, any_llm_used).

    status is "completed" when the LLM authored the section, "recovered" when a
    deterministic fallback was used (LLM down or the call raised).
    """
    sections: Dict[str, str] = {}
    results: List[TaskResult] = []
    any_llm = False

    for task in plan.tasks:
        try:
            content, used = _generate_section(plan, task)
            if not content.strip():
                raise ValueError("empty section content")
            status = "completed" if used else "recovered"
            any_llm = any_llm or used
        except Exception as err:
            # Per-task recovery: one failed section never breaks the document.
            logger.warning("section '%s' failed (%s); recovering.", task.section_heading, err)
            content = _fallback_section(task)
            status = "recovered"

        sections[task.section_heading] = content
        results.append(
            TaskResult(
                id=task.id,
                section_heading=task.section_heading,
                status=status,
                word_count=len(content.split()),
            )
        )
    return sections, results, any_llm


def _generate_section(plan: Plan, task: Task) -> Tuple[str, bool]:
    """Return (content, used_llm)."""
    result = complete(
        SECTION_PROMPT.format(
            title=plan.title,
            doc_type=plan.document_type,
            audience=plan.audience,
            assumptions="; ".join(plan.assumptions) or "none",
            heading=task.section_heading,
            description=task.description or task.title,
        ),
        system=SECTION_SYSTEM,
        temperature=0.5,
    )
    if result.used_llm and result.text.strip():
        return result.text.strip(), True
    return _fallback_section(task), False


def _fallback_section(task: Task) -> str:
    return (
        f"This section addresses {task.title.lower()}. "
        f"{task.description or 'It outlines the relevant details for this part of the document.'}\n\n"
        "- Key point one, with an indicative metric (e.g. 20% efficiency gain).\n"
        "- Key point two, describing the primary consideration.\n"
        "- Key point three, noting a dependency or assumption.\n\n"
        "The content here uses representative mock data and should be reviewed and "
        "tailored with organisation-specific figures before distribution."
    )


# --------------------------------------------------------------------------- #
# Step 3 — REFLECT (the mandatory engineering improvement)
# --------------------------------------------------------------------------- #
def reflect_and_revise(plan: Plan, sections: Dict[str, str]) -> Tuple[Dict[str, str], List[str], bool]:
    """Agent reviews its own draft, then rewrites the flagged sections.

    The specific critique for each section is fed into a revision prompt so the
    fix is actually applied (not a blind re-roll). Section headings are matched
    fuzzily, so a paraphrased heading from the LLM still resolves to a real one.

    Returns (updated sections, human-readable notes, used_llm).
    """
    if not llm_available():
        return sections, ["Reflection skipped: LLM unavailable (offline fallback mode)."], False

    draft = "\n\n".join(f"## {h}\n{body}" for h, body in sections.items())
    draft = draft[:8000]  # keep the reflection prompt bounded

    result = complete(
        REFLECTION_PROMPT.format(title=plan.title, doc_type=plan.document_type, draft=draft),
        system=REFLECTION_SYSTEM,
        temperature=0.2,
    )
    if not result.used_llm:
        return sections, ["Reflection skipped: the LLM call failed after retries."], False

    data = extract_json(result.text)
    if not data:
        return sections, ["Self-check ran; the draft was judged acceptable (no structured issues returned)."], True

    issues = [i for i in data.get("issues", []) if isinstance(i, dict)][:3]
    headings = list(sections.keys())
    notes: List[str] = []
    revised = 0

    for item in issues:
        raw_section = str(item.get("section", "")).strip()
        issue = str(item.get("issue", "")).strip()
        if not issue:
            continue

        heading = _match_heading(raw_section, headings)
        target = heading or raw_section or "General"
        notes.append(f"{target}: {issue}")

        if heading is None:
            continue
        task = next((t for t in plan.tasks if t.section_heading == heading), None)
        if task is None:
            continue

        improved, used = _revise_section(plan, task, sections[heading], issue)
        if used and improved.strip() and improved != sections[heading]:
            sections[heading] = improved
            revised += 1

    notes.append(f"Self-check complete: {revised} of {len(issues)} flagged section(s) revised.")
    return sections, notes, True


def _revise_section(plan: Plan, task: Task, current: str, feedback: str) -> Tuple[str, bool]:
    """Rewrite one section to address specific editor feedback. Returns (content, used_llm)."""
    result = complete(
        REVISION_PROMPT.format(
            title=plan.title,
            doc_type=plan.document_type,
            audience=plan.audience,
            assumptions="; ".join(plan.assumptions) or "none",
            heading=task.section_heading,
            description=task.description or task.title,
            feedback=feedback,
            current=current,
        ),
        system=SECTION_SYSTEM,
        temperature=0.3,
    )
    if result.used_llm and result.text.strip():
        return result.text.strip(), True
    return current, False


def _match_heading(candidate: str, headings: List[str]) -> Optional[str]:
    """Resolve an LLM-supplied heading to a real one: exact -> substring -> fuzzy."""
    if not candidate:
        return None
    norm_map = {_norm(h): h for h in headings}
    cand = _norm(candidate)
    if cand in norm_map:
        return norm_map[cand]
    for nh, original in norm_map.items():
        if cand and (cand in nh or nh in cand):
            return original
    close = difflib.get_close_matches(cand, list(norm_map.keys()), n=1, cutoff=0.6)
    return norm_map[close[0]] if close else None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
