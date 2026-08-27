"""Shared logging setup for the pipeline scripts.

One JSON object per line, every line tagged with the run id, so the nightly log can be
shipped somewhere that alerts rather than only read by a human the morning after.
"""

import json
import logging
import sys

# Attributes LogRecord sets itself. Anything else on the record came from `extra=` and
# belongs in the emitted object.
_BUILTIN_ATTRS = set(
    logging.LogRecord("", 0, "", 0, "", (), None).__dict__
) | {"message", "asctime", "taskName"}


class JsonFormatter(logging.Formatter):
    def __init__(self, run_id: str):
        super().__init__()
        self.run_id = run_id

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "run_id": self.run_id,
            "event": record.getMessage(),
        }
        payload.update(
            {k: v for k, v in record.__dict__.items() if k not in _BUILTIN_ATTRS}
        )
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure(run_id: str, name: str) -> logging.Logger:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(run_id))
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    return logging.getLogger(name)
