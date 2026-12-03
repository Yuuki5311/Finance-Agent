from finance_agent.db.models import User, Job


def test_user_and_job_tablename():
    assert User.__tablename__ == "users"
    assert Job.__tablename__ == "jobs"
