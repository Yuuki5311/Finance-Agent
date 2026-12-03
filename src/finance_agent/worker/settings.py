from typing import ClassVar

from arq.connections import RedisSettings

from finance_agent.config import get_settings
from finance_agent.worker.tasks import run_job


def redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().redis_url)


class WorkerSettings:
    functions: ClassVar = [run_job]
    redis_settings = redis_settings()
    max_jobs = 4
    # Full-market strategy screens can require thousands of serialized
    # provider calls; allow up to one hour while retaining a hard timeout.
    job_timeout = 3600
