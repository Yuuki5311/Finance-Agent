"""A-share code ↔ name catalog with in-process TTL cache."""

from __future__ import annotations

import logging
import re
import threading
import time
import unicodedata
from dataclasses import dataclass

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 24 * 60 * 60
_ST_PREFIX_RE = re.compile(r"^(?:\*ST|ST|N|XD|XR|DR)+", re.IGNORECASE)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

_lock = threading.Lock()
_cached_at: float = 0.0
_catalog: "NameCatalog | None" = None
_fetch_fn = None  # optional override for tests


def normalize_security_name(name: str) -> str:
    """NFKC, strip spaces, upper-case; keep CJK intact."""
    text = unicodedata.normalize("NFKC", (name or "").strip())
    text = re.sub(r"\s+", "", text)
    return text.upper()


def name_lookup_keys(name: str) -> list[str]:
    """Primary normalized name plus a version without ST/N/XD prefixes."""
    primary = normalize_security_name(name)
    if not primary:
        return []
    keys = [primary]
    stripped = _ST_PREFIX_RE.sub("", primary)
    if stripped and stripped != primary:
        keys.append(stripped)
    return keys


@dataclass(frozen=True)
class NameCatalog:
    """Maps normalized names → bare 6-digit codes; codes → display name."""

    name_to_codes: dict[str, tuple[str, ...]]
    code_to_name: dict[str, str]

    def lookup_exact(self, name: str) -> list[str]:
        codes: list[str] = []
        seen: set[str] = set()
        for key in name_lookup_keys(name):
            for code in self.name_to_codes.get(key, ()):
                if code not in seen:
                    seen.add(code)
                    codes.append(code)
        return codes

    def lookup_unique_substring(self, text: str) -> tuple[str, str] | None:
        """Return (code, matched_name) if exactly one code is hit by substring names."""
        hay = normalize_security_name(text)
        if not hay or not _CJK_RE.search(hay):
            return None
        # Longer names first so「青海春天」wins over「春天」if both present.
        hits: dict[str, str] = {}
        for key, codes in sorted(self.name_to_codes.items(), key=lambda kv: -len(kv[0])):
            if len(key) < 2:
                continue
            if key in hay:
                for code in codes:
                    hits.setdefault(code, key)
        if len(hits) == 1:
            code, matched = next(iter(hits.items()))
            return code, matched
        if len(hits) > 1:
            detail = ", ".join(
                f"{self.code_to_name.get(c, c)}({c})" for c in sorted(hits)
            )
            raise ValueError(f"股票名称不唯一，请改用代码：{detail}")
        return None


def build_catalog(rows: list[tuple[str, str]]) -> NameCatalog:
    name_to_codes: dict[str, list[str]] = {}
    code_to_name: dict[str, str] = {}
    for code, name in rows:
        code = str(code).strip().zfill(6)
        if not re.fullmatch(r"\d{6}", code):
            continue
        display = str(name).strip()
        code_to_name[code] = display
        for key in name_lookup_keys(display):
            bucket = name_to_codes.setdefault(key, [])
            if code not in bucket:
                bucket.append(code)
    return NameCatalog(
        name_to_codes={k: tuple(v) for k, v in name_to_codes.items()},
        code_to_name=code_to_name,
    )


def _default_fetch_rows() -> list[tuple[str, str]]:
    import akshare as ak

    frame = ak.stock_info_a_code_name()
    return [(str(r["code"]), str(r["name"])) for _, r in frame.iterrows()]


def set_name_catalog_for_tests(catalog: NameCatalog | None) -> None:
    """Pin or clear the in-process catalog (tests only)."""
    global _catalog, _cached_at
    with _lock:
        _catalog = catalog
        _cached_at = time.monotonic() if catalog is not None else 0.0


def set_fetch_for_tests(fn) -> None:
    global _fetch_fn
    _fetch_fn = fn


def get_name_catalog(*, force_refresh: bool = False) -> NameCatalog | None:
    """Return cached catalog, refreshing from AkShare when stale.

    On fetch failure, returns the previous cache if any; otherwise None.
    """
    global _catalog, _cached_at
    now = time.monotonic()
    with _lock:
        if (
            not force_refresh
            and _catalog is not None
            and (now - _cached_at) < CACHE_TTL_SECONDS
        ):
            return _catalog
        fetch = _fetch_fn or _default_fetch_rows
        try:
            rows = fetch()
            built = build_catalog(rows)
            if built.code_to_name:
                _catalog = built
                _cached_at = now
                return _catalog
        except Exception:
            logger.warning("A-share name catalog refresh failed", exc_info=True)
        return _catalog


def resolve_name_to_code(token: str, catalog: NameCatalog | None = None) -> str:
    """Resolve a bare name token to a 6-digit code, or '' if not found."""
    cat = catalog if catalog is not None else get_name_catalog()
    if cat is None:
        return ""
    exact = cat.lookup_exact(token)
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        detail = ", ".join(f"{cat.code_to_name.get(c, c)}({c})" for c in exact)
        raise ValueError(f"股票名称不唯一，请改用代码：{detail}")
    # Token itself might be a unique substring key already normalized
    hit = cat.lookup_unique_substring(token)
    return hit[0] if hit else ""


def resolve_code_from_query(text: str, catalog: NameCatalog | None = None) -> str:
    """Find a 6-digit code mentioned by name inside free-form text."""
    cat = catalog if catalog is not None else get_name_catalog()
    if cat is None:
        return ""
    hit = cat.lookup_unique_substring(text)
    return hit[0] if hit else ""
