import logging
import logging.handlers
import sys
from pathlib import Path

import structlog

LOG_DIR = Path(__file__).resolve().parent.parent.parent / "logs"

_SHARED_PROCESSORS = [
    structlog.contextvars.merge_contextvars,
    structlog.processors.add_log_level,
    structlog.processors.TimeStamper(fmt="iso"),
]


def _configure_structlog() -> None:
    structlog.configure(
        processors=_SHARED_PROCESSORS + [structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )


def configure_logging() -> None:
    LOG_DIR.mkdir(exist_ok=True)
    _configure_structlog()

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processor=structlog.dev.ConsoleRenderer(),
            foreign_pre_chain=_SHARED_PROCESSORS,
        )
    )

    file_handler = logging.handlers.RotatingFileHandler(
        LOG_DIR / "mesh.jsonl", maxBytes=5_000_000, backupCount=3
    )
    file_handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processor=structlog.processors.JSONRenderer(),
            foreign_pre_chain=_SHARED_PROCESSORS,
        )
    )

    root_logger = logging.getLogger()
    root_logger.handlers = [console_handler, file_handler]
    root_logger.setLevel(logging.INFO)


def configure_subprocess_logging(name: str) -> None:
    LOG_DIR.mkdir(exist_ok=True)
    _configure_structlog()

    file_handler = logging.handlers.RotatingFileHandler(
        LOG_DIR / f"mcp_{name}.jsonl", maxBytes=2_000_000, backupCount=2
    )
    file_handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processor=structlog.processors.JSONRenderer(),
            foreign_pre_chain=_SHARED_PROCESSORS,
        )
    )

    root_logger = logging.getLogger()
    root_logger.handlers = [file_handler]
    root_logger.setLevel(logging.INFO)


def get_logger(*args, **kwargs):
    return structlog.get_logger(*args, **kwargs)
