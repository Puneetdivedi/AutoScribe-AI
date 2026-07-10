"""Deterministic tests that run fully offline — no API key, no running server.

They force the LLM client off so the agent exercises its fallback path, which
means CI can verify the whole Plan -> Execute -> Reflect -> Deliver pipeline
(and the validation/JSON guardrails) without any network access.
"""
from __future__ import annotations

import zipfile

import pytest
from pydantic import ValidationError

from app import agent, document, llm
from app.agent import build_plan, execute_tasks, reflect_and_revise
from app.document import build_document
from app.llm import extract_json
from app.schemas import AgentRequest


@pytest.fixture(autouse=True)
def force_offline(monkeypatch):
    """Pretend no LLM is configured so every stage takes its fallback path.

    build_plan/execute_tasks/reflect_and_revise all read llm._client at call
    time, so nulling it here covers both complete() and llm_available().
    """
    monkeypatch.setattr(llm, "_client", None)
    yield


# --------------------------------------------------------------------------- #
# Pipeline (offline fallbacks)
# --------------------------------------------------------------------------- #
def test_plan_falls_back_without_llm():
    plan, used_llm = build_plan("Write a proposal for a new customer feedback app.")
    assert used_llm is False
    assert len(plan.tasks) >= 4
    headings = [t.section_heading for t in plan.tasks]
    assert len(headings) == len(set(headings))  # headings stay unique


def test_execute_recovers_every_section():
    plan, _ = build_plan("Draft an onboarding improvement report for leadership.")
    sections, results, any_llm = execute_tasks(plan)

    assert any_llm is False
    assert set(sections) == {t.section_heading for t in plan.tasks}
    assert all(r.status == "recovered" for r in results)
    assert all(r.word_count > 0 for r in results)


def test_reflection_is_skipped_offline():
    plan, _ = build_plan("Create a technical design document for a payments service.")
    sections, _, _ = execute_tasks(plan)
    revised, notes, used_llm = reflect_and_revise(plan, sections)

    assert used_llm is False
    assert revised == sections  # nothing changed without an LLM
    assert any("skipped" in n.lower() for n in notes)


def test_build_document_writes_valid_docx(tmp_path, monkeypatch):
    monkeypatch.setattr(document, "OUTPUT_DIR", str(tmp_path))
    plan, _ = build_plan("Prepare a project plan for a website redesign.")
    sections, _, _ = execute_tasks(plan)

    filename = build_document(plan, sections, run_id="testrun")
    out = tmp_path / filename

    assert out.exists() and out.stat().st_size > 0
    # A .docx is a zip container — verify it is well-formed and has content.
    assert zipfile.is_zipfile(out)
    with zipfile.ZipFile(out) as z:
        assert "word/document.xml" in z.namelist()


# --------------------------------------------------------------------------- #
# Guardrails
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("bad", ["", "   ", "short"])
def test_request_validation_rejects_trivial_input(bad):
    with pytest.raises(ValidationError):
        AgentRequest(request=bad)


def test_request_validation_rejects_oversized_input():
    with pytest.raises(ValidationError):
        AgentRequest(request="x" * 4001)


def test_request_validation_accepts_and_trims():
    req = AgentRequest(request="  Write a business report on Q3 sales.  ")
    assert req.request == "Write a business report on Q3 sales."


# --------------------------------------------------------------------------- #
# JSON extraction helper
# --------------------------------------------------------------------------- #
def test_extract_json_from_fenced_block():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}


def test_extract_json_from_surrounding_prose():
    assert extract_json('Sure! Here you go: {"ok": true} — hope that helps.') == {"ok": True}


@pytest.mark.parametrize("garbage", ["", "no json here", "{not valid}"])
def test_extract_json_returns_none_on_garbage(garbage):
    assert extract_json(garbage) is None
