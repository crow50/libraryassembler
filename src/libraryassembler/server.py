"""Start the one server process: uvicorn with a single worker in front of the composed app."""
from __future__ import annotations

import logging
import os
from collections.abc import Mapping

import uvicorn

from .asgi import create_asgi_app
from .config import AppConfig
from .datadir import permission_problems


class SingleWorkerRequired(ValueError):
    """Raised when more than one worker process is asked for."""


def ensure_single_worker(workers: int) -> None:
    """Refuse more than one worker, saying why (ADR 0004)."""
    if workers != 1:
        raise SingleWorkerRequired(
            f"LibraryAssembler runs as one worker process, and {workers} were asked for. The drop-folder and grab "
            "pollers, the scheduler and the move worker run inside that process, so more workers would run each "
            "of them twice (ADR 0004). Start it with one worker; unset WEB_CONCURRENCY if it is set."
        )


def requested_workers(option: int | None = None, environ: Mapping[str, str] | None = None) -> int:
    """The largest worker count asked for by ``--workers`` or by ``WEB_CONCURRENCY``, which uvicorn also reads."""
    environ = os.environ if environ is None else environ
    asked = [option] if option is not None else []
    try:
        asked.append(int(environ["WEB_CONCURRENCY"]))
    except (KeyError, ValueError):
        pass
    return max(asked, default=1)


def serve(config: AppConfig | None = None, *, workers: int = 1) -> None:
    """Serve the household's library on one port, from one process, until stopped."""
    ensure_single_worker(workers)
    config = config or AppConfig.load()
    logging.getLogger("libraryassembler").setLevel(config.log_level.upper())
    if config.home is not None:
        for problem in permission_problems(config.home, config.database_url):
            logging.getLogger("libraryassembler").warning(problem)
    uvicorn.run(
        create_asgi_app(config, announce_setup=True),
        host=config.host,
        port=config.port,
        log_level=config.log_level,
        workers=1,
        # A forwarded client address counts only from the proxies config.toml lists (spec 4.1), so the server must
        # not rewrite it on its own.
        proxy_headers=False,
    )


__all__ = ["SingleWorkerRequired", "ensure_single_worker", "requested_workers", "serve"]
