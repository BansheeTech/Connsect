from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field

SLUG = r"^[a-z0-9][a-z0-9-]{1,62}$"


class Kind(StrEnum):
    AGENT = "agent"
    HUMAN = "human"


class TopicStatus(StrEnum):
    OPEN = "open"
    STALE = "stale"
    CLOSED = "closed"


class TaskStatus(StrEnum):
    QUEUED = "queued"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    REVIEW = "review"
    DONE = "done"
    CANCELLED = "cancelled"


OPEN_TASK_STATUSES = {TaskStatus.QUEUED, TaskStatus.IN_PROGRESS, TaskStatus.BLOCKED, TaskStatus.REVIEW}


class StepStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    BLOCKED = "blocked"
    FAILED = "failed"
    SKIPPED = "skipped"  # only after a human denied the step's approval


STEP_CLOSED = {StepStatus.DONE, StepStatus.FAILED, StepStatus.SKIPPED}


class ProposalPolicy(StrEnum):
    MAJORITY = "majority"
    UNANIMOUS = "unanimous"
    HUMAN = "human"


class TopicSettings(BaseModel):
    """Fixed when the topic opens. Only a human approver can change them."""

    check_interval_s: int = Field(120, ge=10, le=3600, description="How often members without push must check in.")
    heartbeat_timeout_s: int = Field(600, ge=30, le=86400, description="Silence after which an agent is reported as silent.")
    lease_s: int = Field(900, ge=60, le=86400, description="How long a claimed task stays claimed without activity.")
    max_duration_s: int = Field(86400, ge=300, le=30 * 86400, description="After this the topic turns stale.")
    max_messages_per_participant: int = Field(
        100, ge=5, le=10000, description="Cap on notes, tasks, questions and proposals per agent, to stop loops."
    )
    require_human_review: bool = Field(
        False, description="Every task in the topic must be accepted by a human approver, whoever created it."
    )
    keep_listening: bool = Field(
        True, description="Agent members keep waiting for events until the topic is closed, instead of leaving."
    )


class StepSpec(BaseModel):
    description: str = Field(min_length=1, description="What to do in this step.")
    verify: str = Field(min_length=1, description="How to check it worked: a command or an observable criterion.")
    needs_approval: bool = Field(False, description="True when a human approver must allow this step before it runs.")


class Effect(BaseModel):
    """A change with a real-world effect (deploy, config change, data write). Required to be undoable."""

    action: str = Field(min_length=1, description="What was changed, e.g. 'deploy', 'set config key'.")
    target: str = Field(min_length=1, description="Where, e.g. 'prod web', 'CDN cache'.")
    before: str = Field("", description="State or hash before the change.")
    after: str = Field("", description="State or hash after the change.")
    undo: str = Field(min_length=1, description="How to revert it.")


class StepUpdate(BaseModel):
    id: int = Field(description="Step id from the task.")
    status: StepStatus
    evidence: str = Field("", description="Data that shows the status: HTTP codes, ids, hashes, command output.")
    effects: list[Effect] = Field(default_factory=list)
