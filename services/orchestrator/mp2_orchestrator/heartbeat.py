"""Keep long synchronous activities visible to Temporal while native libraries run."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import copy_context
from threading import Event, Thread

from temporalio import activity

log = logging.getLogger("mp2.heartbeat")


@contextmanager
def keep_alive(name: str, interval_seconds: float = 10) -> Iterator[None]:
    """Heartbeat with activity context, and stop the helper before returning a result.

    The activity's start-to-close timeout still bounds a stuck encoder/library. The
    heartbeat timeout detects a dead worker much sooner. Only a stage name is sent,
    never media, transcript text, credentials or other evidence.
    """
    if not activity.in_activity():
        yield  # Direct unit tests and local calls need no Temporal context.
        return
    if interval_seconds <= 0:
        raise ValueError("heartbeat interval must be positive")
    stopped = Event()
    context = copy_context()

    def beat() -> None:
        while not stopped.wait(interval_seconds):
            try:
                activity.heartbeat({"activity": name})
            except Exception:
                log.warning("heartbeat failed for %s", name, exc_info=True)
                return

    activity.heartbeat({"activity": name})
    thread = Thread(target=context.run, args=(beat,), name=f"mp2-heartbeat-{name}", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join()
