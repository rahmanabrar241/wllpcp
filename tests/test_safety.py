"""Test-environment safety. Deliberately its own file with NO setup: it only reads config paths, so even when it
fails it cannot touch a database (test_platform's setup_function reloads the baseline before every test)."""
from app.config import DB_PATH, LOG_DIR, ROOT


def test_tests_never_use_the_real_database():
    """However pytest is invoked (DB_PATH set or not, any file order), tests must run on a throwaway DB/log folder."""
    assert DB_PATH.resolve() != (ROOT / "runtime" / "water.db").resolve()
    assert LOG_DIR.resolve() != (ROOT / "runtime" / "logs").resolve()
