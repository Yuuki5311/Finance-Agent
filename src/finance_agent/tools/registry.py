from finance_agent.config import get_settings
from finance_agent.data.service import DataService, build_data_service

_service: DataService | None = None


def get_data_service() -> DataService:
    global _service
    if _service is None:
        _service = build_data_service(get_settings())
    return _service


def set_data_service(service: DataService | None) -> None:
    """Override (or reset with None) the process-wide DataService; used by tests."""
    global _service
    _service = service
