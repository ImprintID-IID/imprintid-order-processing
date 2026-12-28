import json
import logging
import sys

from .config import get_settings

_EXTRA = ("order_id", "request_id", "method", "path", "status", "ms")


class JsonFormatter(logging.Formatter):
    """One JSON object per line. Holds references only, never PO contents or passwords."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {"time": self.formatTime(record), "level": record.levelname, "logger": record.name}
        entry["message"] = record.getMessage()
        entry |= {k: getattr(record, k) for k in _EXTRA if hasattr(record, k)}
        if record.exc_info and record.exc_info[0]:
            # Exception text can quote document data, so keep only its type and location.
            tb = record.exc_info[2]
            while tb and tb.tb_next:
                tb = tb.tb_next
            where = f"{tb.tb_frame.f_code.co_filename}:{tb.tb_lineno}" if tb else ""
            entry |= {"error": record.exc_info[0].__name__, "where": where}
        return json.dumps(entry)


def configure() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=get_settings().log_level, handlers=[handler], force=True)
    # These log every address, and a Power Automate address contains a secret.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    logging.getLogger("uvicorn.access").disabled = True
