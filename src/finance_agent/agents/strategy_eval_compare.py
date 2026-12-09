"""Worker job: compare old vs new strategy version on built-in eval set."""

from __future__ import annotations

import logging
from uuid import UUID

from finance_agent.db import session as db_session
from finance_agent.db.models import Job, StrategyVersion
from finance_agent.strategies.dsl import StrategyRules
from finance_agent.strategies.eval_compare import run_eval_compare

logger = logging.getLogger(__name__)


async def run_strategy_eval_compare_job(job_id: UUID) -> None:
    async with db_session.async_session_factory() as session:
        job = await session.get(Job, job_id)
        if job is None:
            raise LookupError(f"Job {job_id} not found")
        job.status = "running"
        job.error_text = None
        await session.commit()
        input_json = dict(job.input_json or {})

    try:
        old_id = UUID(str(input_json["old_strategy_version_id"]))
        new_id = UUID(str(input_json["new_strategy_version_id"]))
        eval_set_id = str(input_json.get("eval_set_id") or "default_v1")
        async with db_session.async_session_factory() as session:
            old_ver = await session.get(StrategyVersion, old_id)
            new_ver = await session.get(StrategyVersion, new_id)
            if old_ver is None or new_ver is None:
                raise LookupError("strategy version missing for eval compare")
            old_rules = StrategyRules.model_validate(old_ver.rules_json)
            new_rules = StrategyRules.model_validate(new_ver.rules_json)
            old_label = f"v{old_ver.version}"
            new_label = f"v{new_ver.version}"

        compare = await run_eval_compare(
            old_rules=old_rules,
            new_rules=new_rules,
            old_label=old_label,
            new_label=new_label,
            eval_set_id=eval_set_id,
        )
        result = {
            "old_strategy_version_id": str(old_id),
            "new_strategy_version_id": str(new_id),
            "source_backtest_job_id": input_json.get("source_backtest_job_id"),
            "compare": compare,
        }
        async with db_session.async_session_factory() as session:
            job = await session.get(Job, job_id)
            if job is None:
                raise LookupError(f"Job {job_id} disappeared")
            job.status = "succeeded"
            job.result_json = result
            await session.commit()
    except Exception as exc:
        logger.exception("strategy_eval_compare job %s failed", job_id)
        async with db_session.async_session_factory() as session:
            job = await session.get(Job, job_id)
            if job is not None:
                job.status = "failed"
                job.error_text = f"{type(exc).__name__}: {exc}"
                await session.commit()
        raise
