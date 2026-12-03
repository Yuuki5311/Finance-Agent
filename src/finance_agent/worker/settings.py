from arq.connections import RedisSettings

from finance_agent.config import get_settings
from finance_agent.worker.tasks import run_job


def redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(get_settings().redis_url)


class WorkerSettings:
    functions = [run_job]
    redis_settings = redis_settings()
    max_jobs = 4
    job_timeout = 600
