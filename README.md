# AutoScribe AI — Autonomous Document Agent

[![CI](https://github.com/Puneetdivedi/AutoScribe-AI/actions/workflows/ci.yml/badge.svg)](https://github.com/Puneetdivedi/AutoScribe-AI/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A FastAPI service that takes a natural-language request, **plans its own task
list, executes each step, self-checks its work, and delivers a polished
Microsoft Word (`.docx`) document**.

## Agent workflow

```
POST /agent {"request": "..."}
        │
        ▼
 1. PLAN     → LLM decides document type, title, assumptions, ordered task list
 2. EXECUTE  → generate each section (per-task error recovery)
 3. REFLECT  → agent critiques its own draft and rewrites weak sections
 4. DELIVER  → python-docx builds a formatted .docx  +  JSON summary
```

## The one real engineering improvement: Reflection / self-check

**What:** After drafting all sections, the agent feeds its own draft back to the
LLM as an editor, asks for up to 3 concrete weaknesses and which sections to
improve, then **regenerates only those sections** (`reflect_and_revise` in
`app/agent.py`).

**Why I chose it:** Single-pass LLM output is often plausible but shallow or
inconsistent across sections. Reflection is the highest-leverage quality lever
for document generation and directly targets the "polished output" requirement.

**How it improves the agent:** It turns a one-shot generator into a
self-correcting one — gaps, vague claims and inconsistencies get caught and
fixed before the user ever sees the document, and the returned
`reflection_notes` make the agent's reasoning transparent.

> Supporting robustness (also implemented): **retry + offline fallback** on every
> LLM call (`app/llm.py`), **per-task recovery** during execution, and
> **request validation guardrails** (`app/schemas.py`). If the LLM is
> unavailable, the agent degrades gracefully and still produces a document.

## Tech stack

- **FastAPI** + Uvicorn — REST API
- **Groq** free tier (`llama-3.3-70b-versatile`) — fast, free LLM
- **python-docx** — Word document generation
- **Pydantic v2** — request validation & typed contracts

## Setup

```bash
python -m venv .venv
# Windows:  .venv\Scripts\activate     |  macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env        # then paste your free Groq key from console.groq.com/keys
```

> No key? It still runs — the agent uses its deterministic offline generators
> so you always get a document (great for a resilient demo).

## Run

```bash
uvicorn app.main:app --reload
# Open http://127.0.0.1:8000/docs  for the interactive Swagger UI
```

## Test (two required inputs)

```bash
python test_agent.py
```

- **Test 1 (standard):** a project proposal for a customer-feedback mobile app.
- **Test 2 (complex):** an ambiguous, multi-domain, conflicting-constraint
  request where the agent must pick the document type and state its assumptions.

Generated documents land in `outputs/`.

### Unit tests (offline, no key or server needed)

```bash
pip install -r requirements-dev.txt
pytest
```

These force the LLM client off and verify the full Plan → Execute → Reflect →
Deliver pipeline, the validation guardrails, and JSON extraction — so they run
in CI on every push (see `.github/workflows/ci.yml`) with no network access.

## API

| Method | Path                 | Purpose                                  |
|--------|----------------------|------------------------------------------|
| POST   | `/agent`             | Plan + generate a document               |
| GET    | `/download/{name}`   | Download the generated `.docx`           |
| GET    | `/health`            | Liveness + whether an LLM key is set     |
```
