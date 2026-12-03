from pydantic import BaseModel, Field


class SourceRef(BaseModel):
    index: int
    tool: str
    args_preview: str
    source: str
    as_of: str
    tool_call_id: str


class Signal(BaseModel):
    model_name: str
    ticker: str
    date: str
    value: float  # [-1, 1]
    reasoning: str | None = None
    components: dict[str, float] = Field(default_factory=dict)
    metadata: dict = Field(default_factory=dict)
    horizon_days: int | None = None
    sources: list[SourceRef] = Field(default_factory=list)
