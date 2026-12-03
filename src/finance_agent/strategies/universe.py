import re
import secrets

CONNECT_SAMPLE_NOTE = (
    "未指定股票池：已从沪股通与深股通标的中随机抽取 {n} 只进行筛选，结果不代表全市场。"
)


def normalize_tickers(raw: list[str]) -> list[str]:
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


def sample_connect_universe(tickers: list[str], sample_size: int = 100) -> list[str]:
    pool = normalize_tickers(tickers)
    return secrets.SystemRandom().sample(pool, min(sample_size, len(pool)))
