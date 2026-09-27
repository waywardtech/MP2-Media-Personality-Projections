from contextvars import ContextVar
from threading import Event, current_thread
from threading import enumerate as threads

import pytest

from mp2_orchestrator import heartbeat


def test_direct_calls_do_not_heartbeat(monkeypatch):
    monkeypatch.setattr(heartbeat.activity, "in_activity", lambda: False)
    monkeypatch.setattr(heartbeat.activity, "heartbeat",
                        lambda *args: pytest.fail("heartbeat outside activity context"))
    with heartbeat.keep_alive("direct"):
        pass


@pytest.mark.parametrize("fail_body", [False, True])
def test_helper_preserves_context_and_stops_on_success_or_failure(monkeypatch, fail_body):
    marker = ContextVar("activity-test-marker")
    marker.set("context is present")
    beat_received = Event()
    calls = []
    main_thread = current_thread()
    monkeypatch.setattr(heartbeat.activity, "in_activity", lambda: True)

    def beat(details):
        calls.append((marker.get(), details))
        if current_thread() is not main_thread:
            beat_received.set()

    monkeypatch.setattr(heartbeat.activity, "heartbeat", beat)

    def execute():
        with heartbeat.keep_alive("test", interval_seconds=0.005):
            assert beat_received.wait(2)
            if fail_body:
                raise RuntimeError("activity failed")

    if fail_body:
        with pytest.raises(RuntimeError, match="activity failed"):
            execute()
    else:
        execute()
    assert len(calls) >= 2
    assert all(value == ("context is present", {"activity": "test"}) for value in calls)
    assert not any(thread.name == "mp2-heartbeat-test" for thread in threads())
