"""Pydantic models — the API contract and internal agent data structures."""
from __future__ import annotations

from typing import List
from pydantic import BaseModel, Field, field_validator


class AgentRequest(BaseModel):
    """Incoming request body for POST /agent."""

    request: str = Field(..., description="Natural-language description of the document to produce.")

    @field_validator("request")
    @classmethod
    def _validate_request(cls, v: str) -> str:
        # Guardrail: reject empty / trivially short / oversized requests early.
        v = v.strip()
        if len(v) < 8:
            raise ValueError("Request is too short. Describe the document you need in a sentence or more.")
        if len(v) > 4000:
            raise ValueError("Request is too long (max 4000 characters).")
        return v


class Task(BaseModel):
    """A single unit of work the agent planned for itself."""

    id: int
    title: str
    description: str = ""
    section_heading: str


class Plan(BaseModel):
    """The agent's self-generated execution plan."""

    document_type: str
    title: str
    audience: str = "General business stakeholders"
    assumptions: List[str] = Field(default_factory=list)
    tasks: List[Task] = Field(default_factory=list)


class TaskResult(BaseModel):
    id: int
    section_heading: str
    status: str  # "completed" (LLM-authored) | "recovered" (deterministic fallback)
    word_count: int


class AgentResponse(BaseModel):
    """What POST /agent returns to the caller."""

    status: str
    message: str
    document_type: str
    title: str
    assumptions: List[str]
    plan: List[Task]
    task_results: List[TaskResult]
    reflection_notes: List[str]
    used_llm: bool
    download_url: str
    document_filename: str
