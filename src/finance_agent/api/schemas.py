from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator


USERNAME_MIN_LENGTH = 3
USERNAME_MAX_LENGTH = 32


class RegisterRequest(BaseModel):
    # Length-only rule: no character-class / special-character requirement.
    username: str = Field(min_length=USERNAME_MIN_LENGTH, max_length=USERNAME_MAX_LENGTH)
    password: str = Field(min_length=8, max_length=72)
    invite_code: str = Field(min_length=1, max_length=32)

    @field_validator("username", mode="before")
    @classmethod
    def _strip_username(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("invite_code", mode="before")
    @classmethod
    def _normalize_invite(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value


class InviteCreateRequest(BaseModel):
    note: str | None = Field(default=None, max_length=128)


class InviteOut(BaseModel):
    id: UUID
    code: str
    created_at: datetime
    used_at: datetime | None = None
    used_by: UUID | None = None
    revoked_at: datetime | None = None
    note: str | None = None
    status: str  # available | used | revoked


class InviteListOut(BaseModel):
    month_quota: int
    month_used: int
    month_remaining: int
    items: list[InviteOut]


class AdminInviteOut(BaseModel):
    id: UUID
    code: str
    created_by: UUID
    created_by_username: str
    created_at: datetime
    used_by: UUID | None = None
    used_by_username: str | None = None
    used_at: datetime | None = None
    revoked_at: datetime | None = None
    note: str | None = None
    status: str


class AdminInvitePage(BaseModel):
    total: int
    items: list[AdminInviteOut]


class LoginRequest(BaseModel):
    username: str
    password: str


class UserOut(BaseModel):
    id: UUID
    username: str
    role: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class AttachmentIn(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str | None = "application/octet-stream"
    text: str | None = None
    content_base64: str | None = None


class SingleStockJobRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    context_text: str | None = Field(default=None, max_length=8000)
    attachments: list[AttachmentIn] | None = Field(default=None, max_length=5)
    # Kept for backward compatibility; single-stock UI no longer binds strategies.
    strategy_version_ids: list[UUID] | None = None
    strategy_version_id: UUID | None = None


class StrategyBacktestJobRequest(BaseModel):
    strategy_version_id: UUID | None = None
    strategy_version_ids: list[UUID] | None = None
    ticker: str = Field(
        min_length=1,
        max_length=32,
        description="A-share 6-digit code (exchange suffix optional)",
    )
    start: str
    end: str
    notes: str | None = Field(
        default=None,
        max_length=4000,
        description="User notes: orchestration instructions and/or free-form comments",
    )
    # Backward-compatible alias; prefer `notes`.
    orchestration_text: str | None = Field(default=None, max_length=4000)

    @field_validator("ticker")
    @classmethod
    def normalize_ticker(cls, value: str) -> str:
        from finance_agent.strategies.universe import normalize_market_ticker

        try:
            return normalize_market_ticker(value)
        except ValueError as exc:
            raise ValueError(
                "ticker 须为 6 位 A 股代码（如 600381）或准确证券简称（如 青海春天）"
            ) from exc

    @model_validator(mode="after")
    def validate_backtest_request(self):
        try:
            start = date.fromisoformat(self.start)
            end = date.fromisoformat(self.end)
        except ValueError as exc:
            raise ValueError("start/end must be YYYY-MM-DD") from exc
        if start > end:
            raise ValueError("start must be <= end")
        ids: list[UUID] = []
        if self.strategy_version_ids:
            for item in self.strategy_version_ids:
                if item not in ids:
                    ids.append(item)
        if self.strategy_version_id is not None and self.strategy_version_id not in ids:
            # Legacy single field: append if list empty, else keep list order and
            # ensure legacy id is present at front only when list was empty.
            if not ids:
                ids = [self.strategy_version_id]
        if not ids:
            raise ValueError("strategy_version_ids or strategy_version_id is required")
        self.strategy_version_ids = ids
        self.strategy_version_id = ids[0]
        merged_notes = (self.notes or self.orchestration_text or "").strip()
        self.notes = merged_notes or None
        self.orchestration_text = self.notes
        return self


class StrategyScreenJobRequest(BaseModel):
    strategy_version_ids: list[UUID] = Field(min_length=1)
    start: str
    end: str
    universe: Literal["connect_sample", "custom", "all_a"] | None = None
    tickers: list[str] | None = None
    stock_group_ids: list[UUID] | None = None
    sample_size: int = Field(default=100, ge=1, le=500)
    notes: str | None = Field(
        default=None,
        max_length=4000,
        description="Optional free-text screening notes; quantitative parts become hard filters",
    )
    enable_research_debate: bool = Field(
        default=False,
        description="When true, run multi-view debate + risk gates on Top-N matches",
    )
    debate_top_n: int = Field(default=5, ge=1, le=10)

    @field_validator("universe", mode="before")
    @classmethod
    def normalize_empty_universe(cls, value):
        return None if value == "" else value

    @model_validator(mode="after")
    def validate_date_range(self):
        try:
            start = date.fromisoformat(self.start)
            end = date.fromisoformat(self.end)
        except ValueError as exc:
            raise ValueError("start and end must be ISO dates") from exc
        if start > end:
            raise ValueError("start must be on or before end")
        return self


class StrategyDraftRequest(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    name: str | None = Field(default=None, max_length=255)


class StrategyDraftOut(BaseModel):
    name: str | None = None
    rules_json: dict


DEFAULT_STRATEGY_CATEGORY = "默认策略"


def normalize_strategy_category(value: str | None) -> str:
    text = (value or "").strip()
    return text[:64] if text else DEFAULT_STRATEGY_CATEGORY


class StrategyCategoryCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class StrategyCategoryOut(BaseModel):
    name: str


class StrategyCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = ""
    category: str | None = Field(default=None, max_length=64)
    rules_json: dict
    changelog: str | None = "initial"


class StrategyPatchRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    category: str | None = Field(default=None, max_length=64)


class StrategyVersionCreateRequest(BaseModel):
    rules_json: dict
    changelog: str | None = None


class StrategyOut(BaseModel):
    id: UUID
    name: str
    description: str
    category: str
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
    category: str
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


class PromotionOut(BaseModel):
    job_id: UUID
    attribution: dict | None = None
    draft_patch: dict | None = None
    eval_set_id: str | None = None
    accepted_version_id: str | None = None
    eval_job_id: str | None = None


class PromotionDraftPatchRequest(BaseModel):
    proposed_rules_json: dict
    changelog: str | None = None
    rationale: str | None = None


class PromotionAcceptOut(BaseModel):
    new_version_id: UUID
    version: int
    eval_job_id: UUID
    strategy_id: UUID


class StockGroupCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=500)
    tickers: list[str] | None = None


class StockGroupPatchRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=500)
    tickers: list[str] | None = None


class StockGroupTickersRequest(BaseModel):
    tickers: list[str] = Field(min_length=1)


class StockGroupOut(BaseModel):
    id: UUID
    name: str
    description: str
    tickers: list[str]
    ticker_count: int
    created_at: datetime
    updated_at: datetime


class LimitUpEntryOut(BaseModel):
    ticker: str
    name: str
    board_count: int
    display_board: int
    industry: str = ""
    has_note: bool = False


class LimitUpDayOut(BaseModel):
    date: str
    entries: list[LimitUpEntryOut]


class LimitUpLadderOut(BaseModel):
    as_of: str | None
    days: list[LimitUpDayOut]
    max_board: int
    group_id: UUID | None = None
    synced_tickers: list[str] = Field(default_factory=list)


class LimitUpRefreshRequest(BaseModel):
    days: int = Field(default=15, ge=1, le=30)


class LimitUpNoteUpsertRequest(BaseModel):
    trade_date: date
    ticker: str = Field(min_length=1, max_length=32)
    board_count: int = Field(ge=1, le=30)
    note_text: str = Field(default="", max_length=4000)


class LimitUpNoteOut(BaseModel):
    trade_date: date
    ticker: str
    board_count: int
    note_text: str
    updated_at: datetime | None = None


class AdminUserOut(BaseModel):
    id: UUID
    username: str
    role: str
    is_active: bool
    created_at: datetime
    strategy_count: int = 0
    job_count: int = 0
    group_count: int = 0
    last_active_at: datetime | None = None


class AdminJobOut(BaseModel):
    id: UUID
    owner_user_id: UUID
    owner_username: str
    job_type: str
    status: str
    created_at: datetime
    updated_at: datetime
    error_text: str | None = None
    summary: dict = Field(default_factory=dict)


class AdminJobPage(BaseModel):
    total: int
    items: list[AdminJobOut]


class ActivityLogOut(BaseModel):
    id: UUID
    user_id: UUID | None = None
    username: str
    method: str
    path: str
    status_code: int
    label: str
    detail: dict | None = None
    summary: str | None = None
    feature: str | None = None
    created_at: datetime


class ActivityLogPage(BaseModel):
    total: int
    items: list[ActivityLogOut]


class RecentActivityJobOut(BaseModel):
    id: UUID
    job_type: str
    status: str
    error_text: str | None = None


class RecentActivityOut(BaseModel):
    id: UUID
    label: str
    summary: str = ""
    created_at: datetime
    job: RecentActivityJobOut | None = None


class AdminDailyPoint(BaseModel):
    date: str  # YYYY-MM-DD, Asia/Shanghai
    ops: int = 0
    active_users: int = 0


class AdminCountItem(BaseModel):
    name: str
    count: int


class AdminTopUser(BaseModel):
    user_id: UUID
    username: str
    ops: int


class AdminLlmSummary(BaseModel):
    today_cost_usd: float = 0.0
    period_cost_usd: float = 0.0
    balance_total: float | None = None
    balance_currency: str | None = None
    low_balance: bool = False


class AdminOverviewOut(BaseModel):
    days: int
    user_count: int
    active_today: int
    active_7d: int
    strategy_count: int
    group_count: int
    job_count: int
    op_count: int
    daily: list[AdminDailyPoint]
    features: list[AdminCountItem]
    job_types: list[AdminCountItem]
    job_status: list[AdminCountItem]
    top_users: list[AdminTopUser]
    llm_summary: AdminLlmSummary | None = None


class AdminLlmDailyPoint(BaseModel):
    date: str
    cost_usd: float = 0.0
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


class AdminLlmBucket(BaseModel):
    name: str
    cost_usd: float = 0.0
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


class AdminLlmUserCost(BaseModel):
    user_id: UUID
    username: str
    cost_usd: float = 0.0
    calls: int = 0


class AdminLlmCostOut(BaseModel):
    days: int
    currency: str = "USD"
    today_cost_usd: float = 0.0
    period_cost_usd: float = 0.0
    today_prompt_tokens: int = 0
    today_completion_tokens: int = 0
    period_prompt_tokens: int = 0
    period_completion_tokens: int = 0
    period_calls: int = 0
    daily: list[AdminLlmDailyPoint]
    by_model: list[AdminLlmBucket]
    by_feature: list[AdminLlmBucket]
    by_user: list[AdminLlmUserCost]
    pricing_note: str


class AdminLlmBalanceSnapshotOut(BaseModel):
    id: UUID
    provider: str
    currency: str
    total_balance: float
    granted_balance: float
    topped_up_balance: float
    is_available: bool
    created_at: datetime


class AdminLlmBalanceOut(BaseModel):
    latest: AdminLlmBalanceSnapshotOut | None = None
    low_balance: bool = False
    alert_threshold_usd: float = 5.0
    history: list[AdminLlmBalanceSnapshotOut] = []


class AdminUserStatsOut(BaseModel):
    user_id: UUID
    username: str
    is_active: bool
    created_at: datetime
    last_active_at: datetime | None = None
    strategy_count: int = 0
    group_count: int = 0
    job_count: int = 0
    ops_total: int = 0
    ops_range: int = 0
    login_count: int = 0
    active_days: int = 0
    daily: list[int]  # ops per day, aligned with AdminUserStatsPage.dates
    features: list[AdminCountItem]


class AdminUserStatsPage(BaseModel):
    days: int
    dates: list[str]
    items: list[AdminUserStatsOut]


class AdminUserStrategiesOut(BaseModel):
    user_id: UUID
    username: str
    created_at: datetime
    is_active: bool
    screen_job_count: int = 0
    last_screen_at: datetime | None = None
    strategies: list[StrategyListItemOut]
