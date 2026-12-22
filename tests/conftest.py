import os
import pytest
from querent.datasource import PostgresSource, SQLiteSource
from querent.sample import build_postgres, build_sqlite


@pytest.fixture(scope="session")
def sqlite_src(tmp_path_factory):
    return SQLiteSource(build_sqlite(tmp_path_factory.mktemp("db") / "monsoon.db"))


@pytest.fixture(scope="session")
def pg_src():
    url = os.environ.get("QUERENT_TEST_PG")
    if not url:
        pytest.skip("set QUERENT_TEST_PG to run PostgreSQL tests")
    build_postgres(url)
    return PostgresSource(url)
