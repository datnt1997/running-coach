"""scripts/migrate.sh against scratch databases on the disposable test server."""
import os
import pathlib
import shutil
import subprocess
import uuid
from urllib.parse import urlsplit, urlunsplit

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "migrate.sh"
OWNER_SCRIPT = ROOT / "scripts" / "migrate_owner.sh"
REAL_DIR = ROOT / "app" / "db" / "migrations"
TEST_URL = os.environ.get("TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL not configured")


def _url(dbname: str) -> str:
    parts = urlsplit(TEST_URL)
    return urlunsplit(parts._replace(path=f"/{dbname}"))


def _psql(url: str, sql: str) -> str:
    out = subprocess.run(
        ["psql", url, "-X", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-c", sql],
        capture_output=True, text=True, check=True,
    )
    return out.stdout.strip()


@pytest.fixture
def scratch_db():
    name = f"migrate_scratch_{uuid.uuid4().hex[:8]}_test"
    _psql(_url("postgres"), f'CREATE DATABASE "{name}"')
    try:
        yield _url(name)
    finally:
        _psql(_url("postgres"), f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _run(url, migrations_dir=None, script=SCRIPT, **env):
    e = {**os.environ, "DATABASE_URL": url, **env}
    if migrations_dir:
        e["MIGRATIONS_DIR"] = str(migrations_dir)
    return subprocess.run(["bash", str(script)], capture_output=True, text=True, env=e, cwd=ROOT)


def _recorded(url):
    return _psql(url, "SELECT filename FROM schema_migrations ORDER BY filename").splitlines()


def test_empty_database_gets_every_migration_recorded(scratch_db):
    r = _run(scratch_db)
    assert r.returncode == 0, r.stderr
    assert _recorded(scratch_db) == sorted(p.name for p in REAL_DIR.glob("*.sql"))
    assert _psql(scratch_db, "SELECT to_regclass('public.workout_sessions') IS NOT NULL") == "t"


def test_second_run_applies_nothing_and_exits_zero(scratch_db):
    assert _run(scratch_db).returncode == 0
    before = _psql(scratch_db, "SELECT filename, applied_at FROM schema_migrations ORDER BY 1")
    r = _run(scratch_db)
    assert r.returncode == 0, r.stderr
    assert "applying" not in r.stderr + r.stdout
    assert _psql(scratch_db, "SELECT filename, applied_at FROM schema_migrations ORDER BY 1") == before


def test_new_file_applied_once_and_failing_file_leaves_nothing(scratch_db, tmp_path):
    d = tmp_path / "migs"
    shutil.copytree(REAL_DIR, d)
    assert _run(scratch_db, d).returncode == 0

    (d / "900_ok.sql").write_text("CREATE TABLE mig_ok (id int);")
    assert _run(scratch_db, d).returncode == 0
    assert "900_ok.sql" in _recorded(scratch_db)
    assert _run(scratch_db, d).returncode == 0  # not re-applied (would fail: table exists)

    (d / "901_bad.sql").write_text("CREATE TABLE mig_partial (id int); SELECT 1/0;")
    r = _run(scratch_db, d)
    assert r.returncode != 0
    assert "901_bad.sql" in r.stderr
    assert "901_bad.sql" not in _recorded(scratch_db)
    assert _psql(scratch_db, "SELECT to_regclass('public.mig_partial') IS NULL") == "t"


def test_existing_schema_with_empty_table_is_refused_with_seeding_message(scratch_db):
    _psql(scratch_db, "CREATE TABLE user_goals (id int)")
    r = _run(scratch_db)
    assert r.returncode != 0
    assert "schema_migrations" in r.stderr and "Seed it once" in r.stderr
    assert _recorded(scratch_db) == []
    assert _psql(scratch_db, "SELECT count(*) FROM information_schema.tables WHERE table_name='runners'") == "0"


def test_seeded_existing_database_applies_only_the_rest(scratch_db, tmp_path):
    d = tmp_path / "migs"
    d.mkdir()
    (d / "001_a.sql").write_text("CREATE TABLE a (id int);")
    assert _run(scratch_db, d).returncode == 0
    (d / "002_b.sql").write_text("CREATE TABLE b (id int);")
    assert _run(scratch_db, d).returncode == 0
    assert _recorded(scratch_db) == ["001_a.sql", "002_b.sql"]


def test_migrate_owner_on_a_migrated_database_is_a_no_op(scratch_db):
    assert _run(scratch_db).returncode == 0
    r = _run(scratch_db, script=OWNER_SCRIPT, ALLOWED_EMAILS="Owner@Example.com")
    assert r.returncode == 0, r.stderr


def test_migrate_owner_backfills_existing_rows_when_009_is_pending(scratch_db, tmp_path):
    d = tmp_path / "migs"
    d.mkdir()
    for p in sorted(REAL_DIR.glob("*.sql")):
        if p.name < "009":
            shutil.copy(p, d / p.name)
    assert _run(scratch_db, d).returncode == 0
    _psql(
        scratch_db,
        "INSERT INTO user_goals (id, distance, target_time, race_date, weekly_availability, vdot)"
        " VALUES (gen_random_uuid(), 'half_marathon', '2:00:00', '2027-06-01', '[]', 42.0)",
    )
    shutil.copy(REAL_DIR / "009_runner_ownership.sql", d)

    r = _run(scratch_db, d, script=OWNER_SCRIPT, ALLOWED_EMAILS="Owner@Example.com,x@y.z")
    assert r.returncode == 0, r.stderr
    assert _psql(scratch_db, "SELECT email FROM runners") == "owner@example.com"
    assert "009_runner_ownership.sql" in _recorded(scratch_db)
