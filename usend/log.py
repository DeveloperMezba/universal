"""Logging: quiet by default, rotating file log for troubleshooting."""

from __future__ import annotations

import logging
import logging.handlers
import os

from . import paths

_LOGGER_NAME = "usend"
_configured = False


def setup(verbose: bool = False) -> logging.Logger:
    global _configured
    logger = logging.getLogger(_LOGGER_NAME)
    if _configured:
        if verbose:
            logger.setLevel(logging.DEBUG)
        return logger

    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    try:
        paths.state_dir().mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            paths.log_file(),
            maxBytes=256 * 1024,
            backupCount=2,
            encoding="utf-8",
        )
        handler.setLevel(logging.DEBUG)
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
        )
        logger.addHandler(handler)
    except OSError:
        # Never let logging break a user-visible action.
        logger.addHandler(logging.NullHandler())

    if os.environ.get("USEND_VERBOSE") or verbose:
        stderr = logging.StreamHandler()
        stderr.setLevel(logging.DEBUG)
        stderr.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        logger.addHandler(stderr)

    _configured = True
    return logger


def get(name: str = "usend") -> logging.Logger:
    setup()
    return logging.getLogger(_LOGGER_NAME if name == "usend" else f"{_LOGGER_NAME}.{name}")
