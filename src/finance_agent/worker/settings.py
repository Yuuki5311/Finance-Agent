from typing import ClassVar

from arq.connections import RedisSettings
from arq.cron import cron

from finance_agent.clock import SHANGHAI
from finance_agent.config import get_settings
from finance_agent.limit_up.daily import (
    DAILY_HOUR,
    DAILY_MINUTE,
    refresh_limit_up_daily,
)
from finance_agent.llm.balance import refresh_llm_balance
from finance_agent.worker.tasks import run_job


def redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().redis_url)


class WorkerSettings:
    functions: ClassVar = [run_job, refresh_limit_up_daily, refresh_llm_balance]
    # Cron schedules are evaluated in Shanghai time (the A-share market clock),
    # not the server's system timezone.
    timezone: ClassVar = SHANGHAI
    # 涨停池 is final after the 15:00 close: refresh it every trading weekday at 15:30.
    # DeepSeek balance is polled hourly for the admin cost dashboard.
    cron_jobs: ClassVar = [
        cron(
            refresh_limit_up_daily,
            name="limit_up_daily",
            weekday={0, 1, 2, 3, 4},
            hour=DAILY_HOUR,
            minute=DAILY_MINUTE,
            second=0,
            microsecond=0,
            timeout=600,
        ),
        cron(
            refresh_llm_balance,
            name="llm_balance_hourly",
            hour={0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23},
            minute=0,
            second=0,
            microsecond=0,
            timeout=60,
        ),
    ]
    redis_settings = redis_settings()
    max_jobs = 4
    # Full-market strategy screens can require thousands of serialized
    # provider calls; allow up to one hour while retaining a hard timeout.
    job_timeout = 3600
