"""Audit middleware: record who did what, for the admin console.

Logged: every write request (POST/PUT/PATCH/DELETE) from an authenticated user,
login/registration attempts, and opening a job report. Request bodies are stored
sanitized (secrets masked, long values truncated). Failures to log never affect
the request itself.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any
from uuid import UUID

from jose import JWTError
from sqlalchemy import select

from finance_agent.auth.tokens import decode_access_token
from finance_agent.db import session as db_session
from finance_agent.db.models import ActivityLog, User

logger = logging.getLogger(__name__)

WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
SKIP_PATHS = frozenset({"/health"})
MAX_BODY_BYTES = 256 * 1024
MAX_RESPONSE_BYTES = 4096

_UUID = r"[0-9a-fA-F-]{36}"
_LABELS: list[tuple[str, re.Pattern[str], str]] = [
    (m, re.compile(p), label)
    for m, p, label in [
        ("POST", rf"^/auth/login$", "登录"),
        ("POST", rf"^/auth/register$", "注册"),
        ("POST", rf"^/jobs/single-stock$", "提交单股分析"),
        ("POST", rf"^/jobs/strategy-screen$", "提交策略选股"),
        ("POST", rf"^/jobs/strategy-backtest$", "提交策略回测"),
        ("GET", rf"^/jobs/{_UUID}/report$", "查看任务报告"),
        ("POST", rf"^/strategies/draft$", "解析策略原文"),
        ("POST", rf"^/strategies/categories$", "新建策略分类"),
        ("POST", rf"^/strategies$", "创建策略"),
        ("PATCH", rf"^/strategies/{_UUID}$", "修改策略"),
        ("DELETE", rf"^/strategies/{_UUID}$", "删除策略"),
        ("POST", rf"^/strategies/{_UUID}/versions$", "策略升版"),
        ("POST", rf"^/stock-groups$", "新建股票组"),
        ("PATCH", rf"^/stock-groups/{_UUID}$", "修改股票组"),
        ("DELETE", rf"^/stock-groups/{_UUID}$", "删除股票组"),
        ("POST", rf"^/stock-groups/{_UUID}/tickers$", "股票组添加股票"),
        ("POST", rf"^/stock-groups/{_UUID}/tickers/remove$", "股票组移除股票"),
        ("POST", rf"^/limit-up/refresh$", "刷新涨停数据"),
        ("PUT", rf"^/limit-up/notes$", "保存涨停备注"),
    ]
]
_REPORT_VIEW = re.compile(rf"^/jobs/{_UUID}/report$")
_SENSITIVE_KEY = re.compile(r"pass(word)?|token|secret|api[_-]?key", re.IGNORECASE)


def describe(method: str, path: str) -> str:
    for m, pattern, label in _LABELS:
        if m == method and pattern.match(path):
            return label
    return f"{method} {path}"[:64]


def should_log(method: str, path: str) -> bool:
    if path in SKIP_PATHS:
        return False
    if method in WRITE_METHODS:
        return True
    return method == "GET" and bool(_REPORT_VIEW.match(path))


# Not shown in a user's own "操作记录": auth chatter and passive report opens.
USER_HIDDEN_LABELS = ("登录", "登录失败", "注册", "查看任务报告")


# 操作标签 → 所属功能模块（管理员后台的「使用了什么功能」统计用）
FEATURE_BY_LABEL: dict[str, str] = {
    "创建策略": "我的策略",
    "修改策略": "我的策略",
    "删除策略": "我的策略",
    "策略升版": "我的策略",
    "解析策略原文": "我的策略",
    "新建策略分类": "我的策略",
    "提交单股分析": "单标分析",
    "提交策略选股": "策略选股",
    "提交策略回测": "策略回溯",
    "新建股票组": "股票组",
    "修改股票组": "股票组",
    "删除股票组": "股票组",
    "股票组添加股票": "股票组",
    "股票组移除股票": "股票组",
    "刷新涨停数据": "涨停聚焦",
    "保存涨停备注": "涨停聚焦",
    "查看任务报告": "查看报告",
}
FEATURE_ORDER = ("我的策略", "单标分析", "策略选股", "策略回溯", "股票组", "涨停聚焦", "查看报告")
LOGIN_LABELS = ("登录",)  # successful logins only (status < 400 is checked by callers)


def feature_of(label: str) -> str | None:
    return FEATURE_BY_LABEL.get(label)


def _clip(value: Any, n: int = 60) -> str:
    text = str(value or "").strip()
    return text[:n] + ("…" if len(text) > n else "")


def build_summary(label: str, request_json: Any) -> str | None:
    """Short Chinese description of what the user did, shown in their history."""
    if not isinstance(request_json, dict):
        return None
    g = request_json.get
    tickers = g("tickers") if isinstance(g("tickers"), list) else []
    if label == "创建策略":
        return _clip(g("name")) + (f"（{_clip(g('category'), 20)}）" if g("category") else "")
    if label == "修改策略":
        parts = []
        if g("name"):
            parts.append(f"改名为 {_clip(g('name'), 30)}")
        if g("category"):
            parts.append(f"分类 → {_clip(g('category'), 20)}")
        if g("description") is not None:
            parts.append("修改描述")
        return "，".join(parts) or None
    if label == "策略升版":
        return _clip(g("changelog")) or None
    if label == "解析策略原文":
        return _clip(g("text"))
    if label == "新建策略分类":
        return _clip(g("name"))
    if label == "新建股票组":
        return f"{_clip(g('name'), 30)}（{len(tickers)} 只）"
    if label == "修改股票组":
        parts = []
        if g("name"):
            parts.append(f"改名为 {_clip(g('name'), 30)}")
        if g("tickers") is not None:
            parts.append(f"成员调整为 {len(tickers)} 只")
        return "，".join(parts) or None
    if label in ("股票组添加股票", "股票组移除股票"):
        shown = "、".join(str(t) for t in tickers[:8])
        return shown + (f" 等 {len(tickers)} 只" if len(tickers) > 8 else "")
    if label == "保存涨停备注":
        head = f"{g('ticker') or ''} {g('trade_date') or ''}".strip()
        note = str(g("note_text") or "").strip()
        return f"{head} 删除备注" if not note else f"{head}：{_clip(note, 40)}"
    if label == "提交单股分析":
        return _clip(g("query"), 80)
    if label == "提交策略回测":
        return f"{g('ticker') or ''} · {g('start') or ''} ~ {g('end') or ''}"
    if label == "刷新涨停数据":
        return f"最近 {g('days') or 15} 个交易日"
    return None


def sanitize(value: Any) -> Any:
    """Mask secrets and shrink big values so the log stays small and safe."""
    if isinstance(value, dict):
        return {
            str(k): "***" if _SENSITIVE_KEY.search(str(k)) else sanitize(v)
            for k, v in list(value.items())[:50]
        }
    if isinstance(value, list):
        items = [sanitize(v) for v in value[:20]]
        if len(value) > 20:
            items.append(f"…(共 {len(value)} 项)")
        return items
    if isinstance(value, str) and len(value) > 300:
        return value[:300] + "…"
    return value


def _bearer_user_id(headers: list[tuple[bytes, bytes]]) -> UUID | None:
    for key, value in headers:
        if key.lower() == b"authorization":
            parts = value.decode("latin-1").split(" ", 1)
            if len(parts) == 2 and parts[0].lower() == "bearer":
                try:
                    return UUID(decode_access_token(parts[1].strip())["sub"])
                except (JWTError, KeyError, ValueError):
                    return None
    return None


def _parse_json(raw: bytes) -> Any:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return None


async def record_activity(
    *,
    method: str,
    path: str,
    status_code: int,
    user_id: UUID | None,
    request_json: Any,
    response_json: Any,
) -> None:
    async with db_session.async_session_factory() as session:
        user: User | None = None
        username = ""
        if path in ("/auth/login", "/auth/register"):
            raw_name = ""
            if isinstance(request_json, dict):
                raw_name = str(request_json.get("username") or "")
            username = raw_name.strip().lower()
            if username:
                user = await session.scalar(select(User).where(User.username == username))
        elif user_id is not None:
            user = await session.get(User, user_id)
            username = user.username if user else ""
        if user is None and not username:
            return  # unauthenticated noise (e.g. 401 on a write) — nothing to attribute
        detail: dict[str, Any] = {}
        if request_json is not None:
            detail["request"] = sanitize(request_json)
        if isinstance(response_json, dict) and response_json.get("job_id"):
            detail["job_id"] = str(response_json["job_id"])
        label = describe(method, path)
        if path == "/auth/login" and status_code >= 400:
            label = "登录失败"
            detail["note"] = "登录失败"
        summary = build_summary(label, request_json)
        if summary:
            detail["summary"] = summary
        session.add(
            ActivityLog(
                user_id=user.id if user else None,
                username=username,
                method=method,
                path=path[:255],
                status_code=status_code,
                label=label,
                detail=detail or None,
            )
        )
        await session.commit()


class ActivityLogMiddleware:
    """Pure-ASGI so request/response bodies can be tapped without buffering streams."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not should_log(scope["method"], scope["path"]):
            await self.app(scope, receive, send)
            return

        method, path = scope["method"], scope["path"]
        req_chunks: list[bytes] = []
        req_size = 0
        req_overflow = False
        resp_chunks: list[bytes] = []
        resp_size = 0
        status_holder = {"code": 500}
        capture_response = method == "POST" and path.startswith("/jobs/")

        async def tapped_receive():
            nonlocal req_size, req_overflow
            message = await receive()
            if message["type"] == "http.request" and not req_overflow:
                body = message.get("body", b"")
                req_size += len(body)
                if req_size > MAX_BODY_BYTES:
                    req_overflow = True
                    req_chunks.clear()
                else:
                    req_chunks.append(body)
            return message

        async def tapped_send(message):
            nonlocal resp_size
            if message["type"] == "http.response.start":
                status_holder["code"] = message["status"]
            elif message["type"] == "http.response.body" and capture_response:
                body = message.get("body", b"")
                if resp_size + len(body) <= MAX_RESPONSE_BYTES:
                    resp_chunks.append(body)
                    resp_size += len(body)
            await send(message)

        try:
            await self.app(scope, tapped_receive, tapped_send)
        finally:
            try:
                await record_activity(
                    method=method,
                    path=path,
                    status_code=status_holder["code"],
                    user_id=_bearer_user_id(scope.get("headers", [])),
                    request_json=None if req_overflow else _parse_json(b"".join(req_chunks)),
                    response_json=_parse_json(b"".join(resp_chunks)) if resp_chunks else None,
                )
            except Exception:  # noqa: BLE001 — auditing must never break the request
                logger.warning("activity log failed for %s %s", method, path, exc_info=True)
