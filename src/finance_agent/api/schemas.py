from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class RegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255, pattern=r"^[^@\s]+@[^@\s]+$")
    password: str = Field(min_length=8, max_length=72)


class LoginRequest(BaseModel):
    email: str
    password: str


class UserOut(BaseModel):
    id: UUID
    email: str
    role: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class SingleStockJobRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    strategy_version_ids: list[UUID] | None = None
    strategy_version_id: UUID | None = None


class StrategyDraftRequest(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    name: str | None = Field(default=None, max_length=255)


class StrategyDraftOut(BaseModel):
    name: str | None = None
    rules_json: dict


class StrategyCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = ""
    rules_json: dict
    changelog: str | None = "initial"


class StrategyPatchRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None


class StrategyVersionCreateRequest(BaseModel):
    rules_json: dict
    changelog: str | None = None


class StrategyOut(BaseModel):
    id: UUID
    name: str
    description: str
    visibility: str
    created_at: datetime


class StrategyVersionOut(BaseModel):
    id: UUID
    strategy_id: UUID
    version: int
    rules_json: dict
    changelog: str
    created_at: datetime


class StrategyListItemOut(BaseModel):
    id: UUID
    name: str
    description: str
    visibility: str
    created_at: datetime
    latest_version: StrategyVersionOut | None = None


class StrategyDetailOut(BaseModel):
    strategy: StrategyOut
    versions: list[StrategyVersionOut]
    latest_version_id: UUID | None = None


class JobCreatedOut(BaseModel):
    job_id: UUID


class JobOut(BaseModel):
    id: UUID
    job_type: str
    status: str
    input: dict
    result_summary: dict | None = None
    error_text: str | None = None
    created_at: datetime
    updated_at: datetime


class ReportOut(BaseModel):
    job_id: UUID
    report_markdown: str
    sources: list[dict]
