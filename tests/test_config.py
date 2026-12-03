from finance_agent.config import Settings


def test_settings_defaults_from_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://fa:fa@localhost:5432/finance_agent")
    monkeypatch.setenv("REDIS_URL", "redis://localhost:6379/0")
    monkeypatch.setenv("JWT_SECRET", "test-secret-at-least-32-chars-long")
    s = Settings()
    assert s.market == "CN"
    assert s.data_provider_market == "baostock"
    assert s.data_provider_fundamentals == "akshare"
