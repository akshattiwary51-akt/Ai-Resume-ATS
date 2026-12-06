import pytest

from backend.api import rate_limit


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    rate_limit.reset()
