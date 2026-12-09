import pytest

from backend.api import rate_limit


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    rate_limit.reset()


_NON_UNIT = {"integration", "groq_live", "supabase_live", "browser", "word"}


def pytest_collection_modifyitems(items):
    """Anything not tagged as needing something external counts as a unit test."""
    for item in items:
        if not _NON_UNIT & {m.name for m in item.iter_markers()}:
            item.add_marker(pytest.mark.unit)
