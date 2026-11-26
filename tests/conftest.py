import pytest


@pytest.fixture(autouse=True)
def _fresh_staged_upload():
    """An incomplete upload is remembered by the server; tests must not leak it into each other."""
    from app.main import S
    S.staged = []
    yield
    S.staged = []
