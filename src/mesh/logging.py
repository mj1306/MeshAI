import logging
import logging.handlers
import sys

import structlog

from mesh.paths import ensure_dir, user_log_dir

# Packaged, this is the per-user log dir; in a checkout it is still <repo>/logs.
LOG_DIR = user_log_dir()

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
    ensure_dir(LOG_DIR)
    _configure_structlog()

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processor=structlog.dev.ConsoleRenderer(),
            foreign_pre_chain=_SHARED_PROCESSORS,
        )
    )

    # encoding is explicit because Python would otherwise use the platform
    # default (cp1252 on Windows), which raises on any emoji/CJK/accented
    # character in a log value - e.g. a YouTube video title.
    file_handler = logging.handlers.RotatingFileHandler(
        LOG_DIR / "mesh.jsonl", maxBytes=5_000_000, backupCount=3, encoding="utf-8"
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
    """Point this process's logging at logs/mcp_<name>.jsonl.

    Only meaningful when the server really is its own process. Mesh's own
    servers now run in-process (see mcp_manager/client.py), where this would
    be actively harmful: the handler assignment below *replaces* the root
    handler list, so nine imported servers would silently tear down the
    console and mesh.jsonl handlers that configure_logging() installed, and
    leak eight unclosed file handlers doing it.

    Root already having handlers means the application configured logging
    first, i.e. we are imported into it - so leave well alone. A genuine
    subprocess starts with a bare root logger and falls through.
    """
    root_logger = logging.getLogger()
    if root_logger.handlers:
        return

    ensure_dir(LOG_DIR)
    _configure_structlog()

    file_handler = logging.handlers.RotatingFileHandler(
        LOG_DIR / f"mcp_{name}.jsonl", maxBytes=2_000_000, backupCount=2, encoding="utf-8"
    )
    file_handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processor=structlog.processors.JSONRenderer(),
            foreign_pre_chain=_SHARED_PROCESSORS,
        )
    )

    root_logger.handlers = [file_handler]
    root_logger.setLevel(logging.INFO)


def get_logger(*args, **kwargs):
    return structlog.get_logger(*args, **kwargs)
