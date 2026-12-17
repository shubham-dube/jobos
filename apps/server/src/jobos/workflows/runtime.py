"""DBOS runtime wiring (ADR-0010)."""

from __future__ import annotations

import os
from functools import lru_cache

from dbos import DBOS, DBOSClient, DBOSConfig

from jobos.config import get_settings

APPLY_QUEUE = "apply"  # partitioned by company: at most one running application per employer
DISCOVERY_QUEUE = "discovery"
LINKS_QUEUE = "links"  # link batches; LinkedIn pacing is global (DB-based), not per queue slot
_dbos: DBOS | None = None


def system_db_url() -> str:
    return get_settings().database_url.replace("postgresql+psycopg://", "postgresql://")


def launch(run_schedules: bool = True) -> DBOS:
    """Start DBOS in this process (worker role)."""
    global _dbos
    if _dbos is not None:
        return _dbos
    # import modules so their workflows/steps register before launch
    from . import application, discovery, inbox, links, watchdog  # noqa: F401

    # A fixed application version: DBOS otherwise versions by a hash of the code, and after any update it would not
    # resume applications and link batches that were mid-way (they are written to be replayable across updates).
    config: DBOSConfig = {"name": "jobos", "system_database_url": system_db_url(), "log_level": "INFO",
                          "application_version": os.environ.get("JOBOS_APP_VERSION", "jobos-1")}
    _dbos = DBOS(config=config)
    DBOS.launch()
    # always_update: config in code/env is the source of truth (DBOS persists queue config in Postgres)
    DBOS.register_queue(APPLY_QUEUE, worker_concurrency=get_settings().apply_concurrency, partition_concurrency=1,
                        on_conflict="always_update")
    DBOS.register_queue(DISCOVERY_QUEUE, worker_concurrency=1, on_conflict="always_update")
    # several pastes at once: a batch waiting for the founder no longer holds up the others. LinkedIn pacing and
    # the daily cap are shared across batches (workflows/links.py), so this doesn't speed up LinkedIn.
    DBOS.register_queue(LINKS_QUEUE, worker_concurrency=3, on_conflict="always_update")
    if run_schedules:
        from .discovery import discovery_tick
        from .inbox import inbox_tick
        from .watchdog import watchdog_tick

        DBOS.apply_schedules([
            {"schedule_name": "discovery-tick", "workflow_fn": discovery_tick, "schedule": "*/15 * * * *"},
            {"schedule_name": "inbox-tick", "workflow_fn": inbox_tick, "schedule": "*/5 * * * *"},
            {"schedule_name": "watchdog-tick", "workflow_fn": watchdog_tick, "schedule": "*/5 * * * *"},
        ])
    return _dbos


def shutdown() -> None:
    global _dbos
    if _dbos is not None:
        DBOS.destroy()
        _dbos = None


@lru_cache
def client() -> DBOSClient:
    """Used by the API (and any process) to enqueue workflows and send signals."""
    return DBOSClient(system_database_url=system_db_url())
