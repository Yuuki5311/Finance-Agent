import re

_TICKER_RE = re.compile(r"^(?:(?P<pre>SH|SZ|BJ)[.]?)?(?P<code>\d{6})(?:[.](?P<suf>SH|SZ|BJ))?$", re.IGNORECASE)


def to_bare_code(ticker: str) -> str:
    """Normalize '600000.SH' / 'sh600000' / '600000' to the bare 6-digit code."""
    m = _TICKER_RE.match(ticker.strip())
    if not m:
        raise ValueError(f"Unrecognized A-share ticker: {ticker!r}")
    return m.group("code")
