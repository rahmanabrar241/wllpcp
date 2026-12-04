"""Structured JSON logging with PII redaction (phone numbers, e-mails)."""
import json
import logging
import re
import sys
from datetime import datetime, timezone

from .config import LOG_DIR

_PHONE = re.compile(r"(\+?88)?0?1[3-9]\d{8}")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


def redact(text):
    if text is None:
        return text
    s = str(text)
    s = _PHONE.sub("[REDACTED_PHONE]", s)
    s = _EMAIL.sub("[REDACTED_EMAIL]", s)
    return s


class JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
        }
        extra = getattr(record, "extra_fields", None)
        if extra:
            payload.update({k: redact(v) if isinstance(v, str) else v for k, v in extra.items()})
        return json.dumps(payload, ensure_ascii=False, default=str)


def get_logger(name="water"):
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    fmt = JsonFormatter()
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    fh = logging.FileHandler(LOG_DIR / "app.jsonl", encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(sh)
    logger.addHandler(fh)
    logger.propagate = False
    return logger


def log_event(event, **fields):
    """One line per business event (ingest, fusion, case transition...)."""
    rec = logging.LogRecord("water", logging.INFO, "", 0, event, None, None)
    rec.extra_fields = {"event": event, **fields}
    get_logger().handle(rec)
