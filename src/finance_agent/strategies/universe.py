import re
import secrets

# Hard ceiling for one custom universe / stock group (≈ the whole A-share market),
# shared by stock groups, the screen job API and the screen worker.
MAX_UNIVERSE_TICKERS = 6000

CONNECT_SAMPLE_NOTE = (
    "未指定股票池：已从沪股通与深股通标的中随机抽取 {n} 只进行筛选，结果不代表全市场。"
)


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


def normalize_tickers(raw: list[str]) -> list[str]:
    """Extract bare 6-digit A-share codes from free-form inputs (suffix optional)."""
    normalized: list[str] = []
    seen: set[str] = set()
    for ticker in raw:
        match = re.search(r"(?<!\d)(\d{6})(?!\d)", ticker.strip())
        if match is None:
            continue
        code = match.group(1)
        if code not in seen:
            seen.add(code)
            normalized.append(code)
    return normalized


def normalize_market_ticker(raw: str) -> str:
    """Normalize user input to ``CODE.EXCHANGE``.

    Accepts bare ``600000`` / ``003010``, or suffixed forms; exchange is inferred
    from the 6-digit code (wrong suffixes like ``002351.SH`` become ``002351.SZ``).
    """
    codes = normalize_tickers([raw])
    if not codes:
        raise ValueError(f"Invalid ticker: {raw!r}")
    return to_market_ticker(codes[0])


def try_normalize_market_ticker(raw: str) -> str:
    try:
        return normalize_market_ticker(raw)
    except ValueError:
        return ""


def sample_connect_universe(tickers: list[str], sample_size: int = 100) -> list[str]:
    pool = normalize_tickers(tickers)
    return secrets.SystemRandom().sample(pool, min(sample_size, len(pool)))
