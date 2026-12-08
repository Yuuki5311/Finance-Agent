from finance_agent.strategies.screen_notes import (
    apply_hard_filters,
    heuristic_compile_screen_notes,
)


def test_heuristic_exclude_st_and_price():
    plan = heuristic_compile_screen_notes("排除ST；收盘价大于10；情绪要好适合短线")
    assert plan.hard_filters.exclude_st is True
    assert plan.hard_filters.min_close == 10.0
    assert any("情绪" in x or "短线" in x for x in plan.narrative)
    assert plan.affects_screening()
    assert any("排除 ST" in s for s in plan.applied_summaries)


def test_hard_filter_st_and_price():
    ok, _ = apply_hard_filters(
        ticker="600000",
        bars=[{"close": 12.5}],
        filters=heuristic_compile_screen_notes("排除ST").hard_filters,
        name="浦发银行",
    )
    assert ok
    bad_st, reason = apply_hard_filters(
        ticker="600381",
        bars=[{"close": 5.0}],
        filters=heuristic_compile_screen_notes("排除ST").hard_filters,
        name="*ST春天",
    )
    assert not bad_st and "ST" in reason
    bad_px, _ = apply_hard_filters(
        ticker="600000",
        bars=[{"close": 8.0}],
        filters=heuristic_compile_screen_notes("收盘价大于10").hard_filters,
        name="浦发银行",
    )
    assert not bad_px


def test_empty_notes_inactive():
    plan = heuristic_compile_screen_notes("   ")
    assert not plan.affects_screening()
    assert plan.source_text == ""
