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
