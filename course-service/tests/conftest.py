import os
import secrets
import subprocess
import sys
from unittest.mock import patch

import pytest
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer

from src.core.config import get_settings


@pytest.fixture(scope="module")
def test_database_url():
    with (
        PostgresContainer("postgres:18.1-bookworm", driver="asyncpg") as db,
        RedisContainer("redis:8-alpine") as cache,
    ):
        url = db.get_connection_url()
        with patch.dict(
            os.environ,
            APP__TITLE="Tests",
            DATABASE_URL=url,
            REDIS_URL=f"redis://{cache.get_container_host_ip()}:{cache.get_exposed_port(6379)}/0",
            JWT_SECRET=secrets.token_hex(32),
            WEBHOOK_SECRET=secrets.token_hex(32),
            WEBHOOK_URL="http://localhost/webhooks/check-completed",
            CHECKER_URL="http://localhost/check",
        ):
            get_settings.cache_clear()
            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"], check=True
            )
            yield url
            get_settings.cache_clear()
