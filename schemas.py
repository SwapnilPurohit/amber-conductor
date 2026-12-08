"""Strict Pydantic v2 schemas for Amber Conductor."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    """Base schema with strict field enforcement (forbids extra fields)."""

    model_config = ConfigDict(
        extra="forbid",
        validate_assignment=True,
    )


class Citation(StrictModel):
    """Source-grounded evidence reference extracted from a document or log."""

    source: str
    location: str
    quote: str


class Telemetry(StrictModel):
    """LLM/tool execution telemetry for a specialist or step."""

    model: str
    latency_ms: int = Field(ge=0)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    est_cost_usd: float = Field(ge=0.0)


class Conflict(StrictModel):
    """Cross-agent discrepancy or constraint violation detected during synthesis."""

    agents: list[str]
    issue: str
    severity: str
    citations: list[Citation] = Field(default_factory=list)


class PendingAction(StrictModel):
    """External side-effect action gated by human-in-the-loop approval."""

    action_id: str
    idempotency_key: str
    action_type: str
    target: str
    payload: dict[str, Any]
    reason: str
    status: str = "PENDING"


class SpecialistResult(StrictModel):
    """Structured output returned by a procurement specialist agent."""

    agent_name: str
    summary: str
    structured_data: dict[str, Any]
    confidence: float = Field(ge=0.0, le=1.0)
    needs_human_review: bool
    citations: list[Citation] = Field(default_factory=list)
    telemetry: Telemetry


class JobState(StrictModel):
    """Durable top-level state for an Amber Conductor procurement job."""

    job_id: str
    goal: str
    status: str
    plan: list[dict[str, Any]] = Field(default_factory=list)
    current_step: int = Field(default=0, ge=0)
    conflicts: list[Conflict] = Field(default_factory=list)
    pending_actions: list[PendingAction] = Field(default_factory=list)
    final_report: dict[str, Any] | None = None
    total_cost_usd: float = Field(default=0.0, ge=0.0)
    total_latency_ms: int = Field(default=0, ge=0)
