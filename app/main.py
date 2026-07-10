"""FastAPI application exposing the autonomous document agent.

Endpoints
---------
POST /agent            -> plan, execute, reflect, build .docx, return summary + link
GET  /download/{name}  -> download the generated Word document
GET  /health           -> liveness + whether a real LLM is configured
"""
from __future__ import annotations

import os
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse

from .agent import build_plan, execute_tasks, reflect_and_revise
from .document import OUTPUT_DIR, build_document
from .llm import llm_available
from .schemas import AgentRequest, AgentResponse

app = FastAPI(
    title="AutoScribe AI",
    description="Autonomous agent that plans, writes and delivers a polished Word document.",
    version="1.0.0",
)


@app.get("/", include_in_schema=False)
def root():
    # Convenience: land visitors on the interactive Swagger UI.
    return RedirectResponse(url="/docs")


@app.get("/health")
def health():
    return {"status": "ok", "llm_configured": llm_available()}


@app.post("/agent", response_model=AgentResponse)
def run_agent(payload: AgentRequest):
    run_id = uuid.uuid4().hex[:8]

    # 1) PLAN — agent decides document type + task list autonomously.
    plan, plan_used_llm = build_plan(payload.request)

    # 2) EXECUTE — generate each section with per-task recovery.
    sections, task_results, exec_used_llm = execute_tasks(plan)

    # 3) REFLECT — agent self-checks and revises weak sections.
    sections, reflection_notes, reflect_used_llm = reflect_and_revise(plan, sections)

    # 4) DELIVER — build the .docx.
    try:
        filename = build_document(plan, sections, run_id)
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"Document generation failed: {err}")

    # used_llm reflects what actually served THIS request, not just whether a key exists.
    used_llm = plan_used_llm or exec_used_llm or reflect_used_llm
    recovered = sum(1 for r in task_results if r.status == "recovered")

    if not used_llm:
        status = "offline_fallback"
    elif recovered:
        status = "success_degraded"
    else:
        status = "success"

    message = (
        f"Generated a {plan.document_type} titled '{plan.title}' "
        f"with {len(plan.tasks)} sections."
    )
    if recovered:
        message += f" {recovered} section(s) used recovery fallback."

    return AgentResponse(
        status=status,
        message=message,
        document_type=plan.document_type,
        title=plan.title,
        assumptions=plan.assumptions,
        plan=plan.tasks,
        task_results=task_results,
        reflection_notes=reflection_notes,
        used_llm=used_llm,
        download_url=f"/download/{filename}",
        document_filename=filename,
    )


@app.get("/download/{filename}")
def download(filename: str):
    # Prevent path traversal; only serve from the outputs dir.
    safe = os.path.basename(filename)
    path = os.path.join(OUTPUT_DIR, safe)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Document not found.")
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=safe,
    )
