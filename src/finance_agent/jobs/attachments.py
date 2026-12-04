"""Normalize optional user attachments for single-stock jobs."""

from __future__ import annotations

import base64
import binascii
from typing import Any

MAX_ATTACHMENTS = 5
MAX_DECODED_BYTES = 1_000_000
MAX_STORED_TEXT = 50_000
_TEXT_SUFFIXES = (".txt", ".md", ".csv", ".json", ".log")


def _looks_text(filename: str, content_type: str) -> bool:
    name = filename.lower()
    ctype = (content_type or "").lower()
    if ctype.startswith("text/") or ctype in {"application/json", "application/csv"}:
        return True
    return name.endswith(_TEXT_SUFFIXES)


def extract_text(filename: str, content_type: str, raw: bytes) -> str:
    if _looks_text(filename, content_type):
        return raw.decode("utf-8", errors="replace")[:MAX_STORED_TEXT]
    return (
        f"[Binary file {filename!r} ({content_type or 'unknown'}) attached; "
        "content not extracted in this MVP.]"
    )


def normalize_attachment_payloads(items: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if not items:
        return []
    if len(items) > MAX_ATTACHMENTS:
        raise ValueError(f"At most {MAX_ATTACHMENTS} attachments allowed")
    out: list[dict[str, Any]] = []
    for item in items:
        filename = str(item.get("filename") or "attachment").strip() or "attachment"
        content_type = str(item.get("content_type") or "application/octet-stream")
        text = item.get("text")
        raw: bytes | None = None
        if text is not None:
            raw = str(text).encode("utf-8")
        elif item.get("content_base64"):
            try:
                raw = base64.b64decode(str(item["content_base64"]), validate=False)
            except (binascii.Error, ValueError) as exc:
                raise ValueError(f"Invalid base64 for {filename}") from exc
        else:
            raise ValueError(f"Attachment {filename} missing text/content_base64")
        if len(raw) > MAX_DECODED_BYTES:
            raise ValueError(f"Attachment {filename} exceeds {MAX_DECODED_BYTES} bytes")
        extracted = extract_text(filename, content_type, raw)
        out.append(
            {
                "filename": filename[:255],
                "content_type": content_type[:128],
                "size": len(raw),
                "text": extracted,
            }
        )
    return out
