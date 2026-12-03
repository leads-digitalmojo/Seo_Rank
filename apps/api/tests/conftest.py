from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.health import check_db, check_redis
from app.main import create_app


@pytest.fixture
def client() -> Iterator[TestClient]:
    """App with external dependencies stubbed, so tests need no live services."""
    app = create_app()

    async def up() -> bool:
        return True

    app.dependency_overrides[check_db] = up
    app.dependency_overrides[check_redis] = up
    with TestClient(app) as c:
        yield c
