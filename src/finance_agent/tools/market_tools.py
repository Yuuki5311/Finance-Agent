import re
from typing import Any
from uuid import UUID

from finance_agent.tools.audit import audited_tool_call
from finance_agent.tools.registry import get_data_service

_USELESS_HOTSPOT_RE = re.compile(
    r"(上涨家数|下跌家数|涨停家数|跌停家数|\d+\s*家上涨|\d+\s*家下跌|两市成交|北向资金今日)"
)


async def get_bars_tool(
    job_id: UUID, ticker: str, start: str, end: str, adjust: str = "qfq"
) -> dict[str, Any]:
    args = {"ticker": ticker, "start": start, "end": end, "adjust": adjust}

    async def _run() -> tuple[Any, dict[str, Any]]:
        result = await get_data_service().get_bars(ticker, start, end, adjust)
        return result.model_dump(mode="json")["bars"], result.meta.model_dump(mode="json")

    return await audited_tool_call(job_id, "get_bars", args, _run)


async def get_fundamentals_tool(job_id: UUID, ticker: str, as_of: str) -> dict[str, Any]:
    args = {"ticker": ticker, "as_of": as_of}

    async def _run() -> tuple[Any, dict[str, Any]]:
        result = await get_data_service().get_fundamentals(ticker, as_of)
        return result.model_dump(mode="json")["fields"], result.meta.model_dump(mode="json")

    return await audited_tool_call(job_id, "get_fundamentals", args, _run)


async def get_announcements_tool(
    job_id: UUID, ticker: str, limit: int = 8
) -> dict[str, Any]:
    args = {"ticker": ticker, "limit": limit}

    async def _run() -> tuple[Any, dict[str, Any]]:
        result = await get_data_service().search_announcements(ticker, limit=limit)
        return (
            [item.model_dump(mode="json") for item in result.items],
            result.meta.model_dump(mode="json"),
        )

    return await audited_tool_call(job_id, "search_announcements", args, _run)


def _clean_profile_value(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if text in {"", "nan", "None", "--"}:
        return None
    return text


def _fmt_pct(value: Any) -> str | None:
    try:
        return f"{float(value):+.2f}%"
    except (TypeError, ValueError):
        return None


# Cache half-year industry ranking within the process (keyed by as-of date).
_HALF_YEAR_RANK_CACHE: dict[str, list[tuple[str, float]]] = {}


def _half_year_industry_ranking(as_of: str) -> list[tuple[str, float]]:
    """Return [(board_name, half_year_pct_change), ...] sorted desc by return."""
    cached = _HALF_YEAR_RANK_CACHE.get(as_of)
    if cached is not None:
        return cached

    from concurrent.futures import ThreadPoolExecutor, as_completed
    from datetime import date, datetime, timedelta

    import akshare as ak

    try:
        as_of_date = date.fromisoformat(as_of)
    except ValueError:
        as_of_date = datetime.now().date()
    start = (as_of_date - timedelta(days=185)).strftime("%Y%m%d")
    end = as_of_date.strftime("%Y%m%d")

    name_df = ak.stock_board_industry_name_ths()
    names = [
        str(x).strip()
        for x in name_df["name"].tolist()
        if str(x).strip()
    ]

    def _one(name: str) -> tuple[str, float | None]:
        try:
            hist = ak.stock_board_industry_index_ths(
                symbol=name, start_date=start, end_date=end
            )
            if hist is None or len(hist) < 2 or "收盘价" not in hist.columns:
                return name, None
            first = float(hist["收盘价"].iloc[0])
            last = float(hist["收盘价"].iloc[-1])
            if first == 0:
                return name, None
            return name, (last / first - 1.0) * 100.0
        except Exception:  # noqa: BLE001
            return name, None

    ranking: list[tuple[str, float]] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_one, n) for n in names]
        for fut in as_completed(futs):
            name, pct = fut.result()
            if pct is not None:
                ranking.append((name, pct))
    ranking.sort(key=lambda item: item[1], reverse=True)
    _HALF_YEAR_RANK_CACHE[as_of] = ranking
    return ranking


_INDUSTRY_STOPWORDS = frozenset(
    {"相关", "服务", "行业", "其他", "综合", "业务", "一般", "制造", "制造业"}
)


def _match_industry_board(industry: str, board_names: list[str]) -> str | None:
    """Best-effort match company industry label to a board name."""
    text = industry.strip()
    if not text:
        return None
    if text in board_names:
        return text
    for name in board_names:
        if text in name or name in text:
            return name
    # Strip common suffixes like Ⅱ/Ⅲ and retry containment.
    compact = re.sub(r"[ⅠⅡⅢIV\d\s]+$", "", text)
    if compact and compact != text:
        for name in board_names:
            if compact in name or name in compact:
                return name
    # Token overlap: e.g. 互联网和相关服务 ↔ 互联网电商
    seed = compact or text
    tokens = [
        t
        for t in re.split(r"[和及与、,/／\-\s]+", seed)
        if len(t) >= 2 and t not in _INDUSTRY_STOPWORDS
    ]
    best: str | None = None
    best_score = 0.0
    for name in board_names:
        score = 0.0
        for token in tokens:
            if token in name or name in token:
                score += len(token)
        if score > best_score:
            best_score = score
            best = name
    return best if best_score >= 2 else None


def _hotspot(
    title: str,
    *,
    kind: str,
    published_at: str = "",
    **extra: Any,
) -> dict[str, Any] | None:
    title = title.strip()
    if not title or _USELESS_HOTSPOT_RE.search(title):
        return None
    item: dict[str, Any] = {"title": title, "published_at": published_at, "kind": kind}
    for key, value in extra.items():
        if value is not None:
            item[key] = value
    return item


async def get_company_context_tool(job_id: UUID, ticker: str) -> dict[str, Any]:
    """Soft company profile + sector/industry hotspots via AkShare (best-effort)."""
    args = {"ticker": ticker}

    async def _run() -> tuple[Any, dict[str, Any]]:
        from datetime import UTC, datetime

        import asyncio

        from finance_agent.data.providers.akshare_common import to_bare_code

        now = datetime.now(UTC)
        as_of = now.date().isoformat()
        # Offline / unit tests use fake market — skip live AkShare calls.
        if get_data_service().market_provider_name == "fake":
            meta = {
                "source": "fake",
                "as_of": as_of,
                "adjust": "none",
                "fetched_at": now.isoformat(),
                "pit_compliant": False,
                "pit_approx": True,
                "degraded": True,
                "note": "company context skipped under fake market provider",
            }
            return {"profile": {}, "headlines": []}, meta

        code = to_bare_code(ticker)
        profile: dict[str, str] = {}
        headlines: list[dict[str, Any]] = []
        note_parts: list[str] = []
        sources_used: list[str] = []

        def _merge_profile(data: dict[str, str]) -> None:
            for key, value in data.items():
                cleaned = _clean_profile_value(value)
                if cleaned and key not in profile:
                    profile[key] = cleaned

        def _append_hotspot(item: dict[str, Any] | None) -> None:
            if item is None:
                return
            title = item["title"]
            if any(h.get("title") == title for h in headlines):
                return
            headlines.append(item)

        # Primary: Eastmoney quote card (may rate-limit).
        try:
            import akshare as ak

            def _info() -> Any:
                return ak.stock_individual_info_em(symbol=code)

            info_df = await asyncio.to_thread(_info)
            if info_df is not None and len(info_df) > 0:
                cols = list(info_df.columns)
                if len(cols) >= 2:
                    parsed: dict[str, str] = {}
                    for row in info_df.to_dict("records"):
                        k = str(row.get(cols[0], "")).strip()
                        v = _clean_profile_value(row.get(cols[1]))
                        if k and v:
                            parsed[k] = v
                    _merge_profile(parsed)
                    if parsed:
                        sources_used.append("stock_individual_info_em")
        except Exception as exc:  # noqa: BLE001
            note_parts.append(f"em profile unavailable: {type(exc).__name__}")

        # Fallback: cninfo company profile (industry / business scope).
        if not profile.get("行业") and not profile.get("所属行业"):
            try:
                import akshare as ak

                def _cninfo() -> Any:
                    return ak.stock_profile_cninfo(symbol=code)

                cn_df = await asyncio.to_thread(_cninfo)
                if cn_df is not None and len(cn_df) > 0:
                    row = cn_df.to_dict("records")[0]
                    mapped = {
                        "股票简称": row.get("A股简称") or row.get("公司名称"),
                        "所属行业": row.get("所属行业"),
                        "行业": row.get("所属行业"),
                        "所属市场": row.get("所属市场"),
                        "上市时间": row.get("上市日期"),
                        "主营业务": row.get("主营业务"),
                        "经营范围": row.get("经营范围"),
                        "公司名称": row.get("公司名称"),
                    }
                    before = len(profile)
                    _merge_profile({k: str(v) for k, v in mapped.items() if v is not None})
                    if len(profile) > before:
                        sources_used.append("stock_profile_cninfo")
            except Exception as exc:  # noqa: BLE001
                note_parts.append(f"cninfo profile unavailable: {type(exc).__name__}")

        # Supplement: THS main business text when still thin.
        if not profile.get("主营业务"):
            try:
                import akshare as ak

                def _zyjs() -> Any:
                    return ak.stock_zyjs_ths(symbol=code)

                zy_df = await asyncio.to_thread(_zyjs)
                if zy_df is not None and len(zy_df) > 0:
                    row = zy_df.to_dict("records")[0]
                    mapped = {
                        "主营业务": row.get("主营业务"),
                        "产品类型": row.get("产品类型"),
                        "产品名称": row.get("产品名称"),
                        "经营范围": row.get("经营范围"),
                    }
                    before = len(profile)
                    _merge_profile({k: str(v) for k, v in mapped.items() if v is not None})
                    if len(profile) > before:
                        sources_used.append("stock_zyjs_ths")
            except Exception as exc:  # noqa: BLE001
                note_parts.append(f"ths business unavailable: {type(exc).__name__}")

        industry_label = profile.get("行业") or profile.get("所属行业") or ""

        # Primary: ~half-year industry performance (THS industry index).
        try:
            ranking = await asyncio.to_thread(_half_year_industry_ranking, as_of)
            if ranking:
                board_names = [name for name, _ in ranking]
                matched = _match_industry_board(industry_label, board_names)
                if matched:
                    pct_map = dict(ranking)
                    matched_pct = pct_map.get(matched)
                    pct = _fmt_pct(matched_pct)
                    title = f"所属行业「{matched}」近半年涨跌 {pct or '—'}"
                    matched_rank = next(
                        (i + 1 for i, (n, _) in enumerate(ranking) if n == matched),
                        None,
                    )
                    _append_hotspot(
                        _hotspot(
                            title,
                            kind="related_industry",
                            published_at=as_of,
                            half_year_pct=matched_pct,
                            half_year_rank=matched_rank,
                            half_year_universe=len(ranking),
                        )
                    )
                for name, pct_val in ranking[:5]:
                    pct = _fmt_pct(pct_val)
                    title = f"近半年涨幅居前行业：{name} {pct or ''}".strip()
                    _append_hotspot(
                        _hotspot(
                            title,
                            kind="industry_rank",
                            published_at=as_of,
                            half_year_pct=pct_val,
                        )
                    )
                if any(
                    h.get("kind") in {"related_industry", "industry_rank"}
                    for h in headlines
                ):
                    sources_used.append("stock_board_industry_index_ths_half_year")
        except Exception as exc:  # noqa: BLE001
            note_parts.append(f"half-year industry hotspot unavailable: {type(exc).__name__}")

        # Related concept heat for this ticker (sector/theme linkage).
        try:
            import akshare as ak

            em_symbol = (
                f"SH{code}" if code.startswith(("5", "6", "9")) else f"SZ{code}"
            )

            def _keywords() -> Any:
                return ak.stock_hot_keyword_em(symbol=em_symbol)

            kw_df = await asyncio.to_thread(_keywords)
            if kw_df is not None and len(kw_df) > 0:
                name_col = next(
                    (c for c in ("概念名称", "概念", "名称") if c in kw_df.columns),
                    None,
                )
                heat_col = next(
                    (c for c in ("热度", "人气值") if c in kw_df.columns),
                    None,
                )
                for row in kw_df.head(3).to_dict("records"):
                    concept = str(row.get(name_col) or "").strip() if name_col else ""
                    if not concept:
                        continue
                    heat = str(row.get(heat_col) or "").strip() if heat_col else ""
                    title = f"关联概念「{concept}」"
                    if heat:
                        title += f" 热度 {heat}"
                    _append_hotspot(
                        _hotspot(title, kind="related_concept", published_at=as_of)
                    )
                if any(h.get("kind") == "related_concept" for h in headlines):
                    sources_used.append("stock_hot_keyword_em")
        except Exception as exc:  # noqa: BLE001
            note_parts.append(f"concept hotspot unavailable: {type(exc).__name__}")

        # Fallback: daily industry leaders only when half-year ranking failed.
        if not any(h.get("kind") == "industry_rank" for h in headlines):
            try:
                import akshare as ak
                import pandas as pd

                def _industry_summary() -> Any:
                    return ak.stock_board_industry_summary_ths()

                industry_df = await asyncio.to_thread(_industry_summary)
                if industry_df is not None and len(industry_df) > 0:
                    board_col = "板块" if "板块" in industry_df.columns else None
                    chg_col = "涨跌幅" if "涨跌幅" in industry_df.columns else None
                    lead_col = "领涨股" if "领涨股" in industry_df.columns else None
                    if board_col and chg_col:
                        ranked = industry_df.copy()
                        ranked[chg_col] = pd.to_numeric(
                            ranked[chg_col], errors="coerce"
                        )
                        ranked = ranked.dropna(subset=[chg_col]).sort_values(
                            chg_col, ascending=False
                        )
                        if not any(h.get("kind") == "related_industry" for h in headlines):
                            board_names = [
                                str(x).strip()
                                for x in ranked[board_col].tolist()
                                if str(x).strip()
                            ]
                            matched = _match_industry_board(industry_label, board_names)
                            if matched:
                                row = ranked.loc[
                                    ranked[board_col].astype(str).str.strip()
                                    == matched
                                ].iloc[0]
                                pct = _fmt_pct(row[chg_col])
                                title = f"所属行业「{matched}」今日涨跌 {pct or '—'}"
                                _append_hotspot(
                                    _hotspot(
                                        title,
                                        kind="related_industry",
                                        published_at=as_of,
                                    )
                                )
                        for _, row in ranked.head(5).iterrows():
                            name = str(row.get(board_col) or "").strip()
                            if not name:
                                continue
                            pct = _fmt_pct(row.get(chg_col))
                            lead = (
                                str(row.get(lead_col) or "").strip() if lead_col else ""
                            )
                            title = f"今日涨幅居前行业：{name} {pct or ''}".strip()
                            if lead:
                                title += f"（领涨 {lead}）"
                            _append_hotspot(
                                _hotspot(
                                    title, kind="industry_rank", published_at=as_of
                                )
                            )
                        if any(h.get("kind") == "industry_rank" for h in headlines):
                            sources_used.append("stock_board_industry_summary_ths")
            except Exception as exc:  # noqa: BLE001
                note_parts.append(
                    f"daily industry hotspot unavailable: {type(exc).__name__}"
                )

        # Prefer half-year industry context, then concepts / daily fallbacks.
        kind_order = {"related_industry": 0, "industry_rank": 1, "related_concept": 2}
        headlines.sort(key=lambda h: kind_order.get(h.get("kind") or "", 9))

        if not profile:
            note_parts.append("company profile empty after fallbacks")
        if not headlines:
            note_parts.append("sector hotspot empty after fallbacks")

        meta = {
            "source": "akshare",
            "as_of": as_of,
            "adjust": "none",
            "fetched_at": now.isoformat(),
            "pit_compliant": False,
            "pit_approx": True,
            "degraded": bool(note_parts) or not profile,
            "note": "; ".join(
                ([f"sources={','.join(sources_used)}"] if sources_used else [])
                + note_parts
            )
            or None,
        }
        return {"profile": profile, "headlines": headlines}, meta

    return await audited_tool_call(job_id, "get_company_context", args, _run)
