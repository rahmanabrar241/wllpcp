"""Loaded by pytest before any test module is imported: force a throwaway database and log folder, so no test
can touch runtime/water.db or runtime/logs, whatever the invocation (plain `pytest -q`, CI) or file order.
(Without this, the first test file that imports app.main fixes app.config.DB_PATH to the real runtime DB.)"""
import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="wllpcp_tests_")
os.environ["DB_PATH"] = os.path.join(_tmp, "test.db")
os.environ["LOG_DIR"] = os.path.join(_tmp, "logs")
