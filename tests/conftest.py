import os
from pathlib import Path

import pytest
from sqlalchemy import text

from radar import db

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="session")
def engine():
    url = db.database_url("RADAR_TEST_DATABASE_URL")
    assert url.rsplit("/", 1)[1].endswith("_test")
    engine = db.make_engine(url)
    with engine.begin() as conn:
        conn.execute(text("drop schema public cascade"))
        conn.execute(text("create schema public"))
    db.migrate(url)
    yield engine
    engine.dispose()


@pytest.fixture
def clean(engine):
    with engine.begin() as conn:
        names = ", ".join(f'"{t.name}"' for t in db.metadata.sorted_tables)
        conn.execute(text(f"truncate {names} cascade"))
    return engine


@pytest.fixture
def fixture_bytes():
    return lambda name: (FIXTURES / name).read_bytes()
