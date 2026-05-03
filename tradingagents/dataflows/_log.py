"""Centralized logging for the dataflows layer.

Writes every vendor call attempt — success, empty-result, rate-limit fallback,
or hard failure — to ``<results_dir>/dataflows.log`` so users can ``grep`` for
which API didn't return data and why.

Console output stays at WARNING+ to keep stdout quiet during analyst runs;
the file logger captures the full INFO-level trail.
"""
from __future__ import annotations

import logging
import logging.handlers
import os
from pathlib import Path

_LOGGER: logging.Logger | None = None
_LOG_PATH: Path | None = None


def _resolve_log_dir() -> Path:
    """Resolve the log directory from config, falling back gracefully if the
    config module isn't importable yet (avoids import-time circular deps)."""
    try:
        from .config import get_config

        results_dir = get_config().get("results_dir")
    except Exception:
        results_dir = None
    if not results_dir:
        results_dir = os.path.join(os.path.expanduser("~"), ".tradingagents", "logs")
    p = Path(results_dir).expanduser()
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_logger() -> logging.Logger:
    """Module-level logger writing to <results_dir>/dataflows.log."""
    global _LOGGER, _LOG_PATH
    if _LOGGER is not None:
        return _LOGGER

    logger = logging.getLogger("tradingagents.dataflows")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    log_dir = _resolve_log_dir()
    log_path = log_dir / "dataflows.log"
    file_handler = logging.handlers.RotatingFileHandler(
        log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(
        logging.Formatter(
            "%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(file_handler)

    # Console gets only WARNING+ so the analyst run isn't noisy.
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.WARNING)
    console_handler.setFormatter(
        logging.Formatter("[dataflows %(levelname)s] %(message)s")
    )
    logger.addHandler(console_handler)

    _LOGGER = logger
    _LOG_PATH = log_path
    logger.info("=" * 60)
    logger.info("dataflows log opened at %s", log_path)
    return logger


def get_log_path() -> Path | None:
    """Return the absolute path to the active log file, or None if not yet initialised."""
    if _LOG_PATH is None:
        get_logger()
    return _LOG_PATH


def fmt_args(args: tuple, kwargs: dict, max_chars: int = 200) -> str:
    """Compact representation of (args, kwargs) for log lines."""
    parts = [repr(a) for a in args] + [f"{k}={v!r}" for k, v in kwargs.items()]
    s = ", ".join(parts)
    if len(s) > max_chars:
        s = s[: max_chars - 3] + "..."
    return s
