import re
import secrets

from finance_agent.data.security_names import resolve_code_from_query, resolve_name_to_code

# Hard ceiling for one custom universe / stock group (≈ the whole A-share market),
# shared by stock groups, the screen job API and the screen worker.
MAX_UNIVERSE_TICKERS = 6000

CONNECT_SAMPLE_NOTE = (
    "未指定股票池：已从沪股通与深股通标的中随机抽取 {n} 只进行筛选，结果不代表全市场。"
)

_CODE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")


def to_market_ticker(code: str) -> str:
    """Convert a bare six-digit A-share code to ``CODE.EXCHANGE``."""
    normalized = code.strip()
    if not re.fullmatch(r"\d{6}", normalized):
        raise ValueError(f"Invalid A-share code: {code!r}")
    exchange = {
        "6": "SH",
        "9": "SH",
        "0": "SZ",
        "2": "SZ",
        "3": "SZ",
        "4": "BJ",
        "8": "BJ",
    }.get(normalized[0])
    if exchange is None:
        raise ValueError(f"Unsupported A-share code: {code!r}")
    return f"{normalized}.{exchange}"


def _token_to_code(token: str) -> str:
    """Extract a bare 6-digit code from a free-form token (code or security name)."""
    text = (token or "").strip()
    if not text:
        return ""
    match = _CODE_RE.search(text)
    if match:
        return match.group(1)
    return resolve_name_to_code(text)


def normalize_tickers(raw: list[str]) -> list[str]:
    """Extract bare 6-digit A-share codes from free-form inputs.

    Accepts codes (suffix optional) and A-share security names (e.g. ``青海春天``).
    Unknown tokens are skipped; ambiguous names raise ``ValueError``.
    """
    normalized: list[str] = []
    seen: set[str] = set()
    for ticker in raw:
        code = _token_to_code(ticker)
        if not code:
            continue
        if code not in seen:
            seen.add(code)
            normalized.append(code)
    return normalized


def normalize_market_ticker(raw: str) -> str:
    """Normalize user input to ``CODE.EXCHANGE``.

    Accepts bare ``600000`` / ``003010``, suffixed forms, or a unique security name
    like ``青海春天``. Exchange is inferred from the 6-digit code.
    """
    text = (raw or "").strip()
    codes = normalize_tickers([text])
    if codes:
        return to_market_ticker(codes[0])
    # Whole-phrase name inside a longer string (e.g. pasted label)
    from_query = resolve_code_from_query(text)
    if from_query:
        return to_market_ticker(from_query)
    raise ValueError(f"无法识别股票代码或名称: {raw!r}")


def try_normalize_market_ticker(raw: str) -> str:
    try:
        return normalize_market_ticker(raw)
    except ValueError:
        return ""


def resolve_market_ticker_from_query(query: str) -> str:
    """Resolve ``CODE.EXCHANGE`` from a free-form analysis query (code or unique name)."""
    text = (query or "").strip()
    if not text:
        return ""
    match = _CODE_RE.search(text)
    if match:
        return to_market_ticker(match.group(1))
    try:
        code = resolve_code_from_query(text)
    except ValueError:
        return ""
    return to_market_ticker(code) if code else ""


def sample_connect_universe(tickers: list[str], sample_size: int = 100) -> list[str]:
    pool = normalize_tickers(tickers)
    return secrets.SystemRandom().sample(pool, min(sample_size, len(pool)))
