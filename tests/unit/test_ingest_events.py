"""An ingest, as it happens: the upload panel's event stream.

The ingest may run in another process (the arq worker), so its steps cannot be
drained from a tracer the API holds. The run publishes snapshots to the trace
store while it works; `GET /ingest/{id}/events` reads them back and relays
what changed. These tests pin both halves, and the rule every job route keeps:
someone else's job is unknown, not forbidden.
"""

from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from graphrag.api.app import create_app
from graphrag.config.settings import APICfg, AuthCfg, Secrets, Settings
from graphrag.container import Container
from graphrag.jobs import JobStatus, JobStore
from graphrag.trace import Tracer, step
from graphrag.trace import steps as registry
from graphrag.trace.ingest import _publish_live, run_traced
from graphrag.trace.store import TraceStore

# ── the run publishes while it works ─────────────────────────────────────────


def test_a_running_ingest_is_visible_before_it_finishes():
    store = TraceStore(None)
    tracer = Tracer("job1", registry.INGEST, owner="alice")
    stop = _publish_live(tracer, store, every=0.01)
    try:
        from graphrag.trace import use_tracer

        with use_tracer(tracer), step(registry.INGEST_LOAD, path="a.pdf"):
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                record = store.get("job1", owner="alice")
                if record and record["steps"]:
                    break
                time.sleep(0.01)
    finally:
        stop()
    record = store.get("job1", owner="alice")
    assert record is not None and record["status"] == "running"
    assert record["steps"][0]["name"] == registry.INGEST_LOAD


def test_live_snapshots_do_not_flood_the_recent_runs_list():
    store = TraceStore(None)
    store.save_live({"trace_id": "j", "owner": "alice", "steps": []})
    store.save_live({"trace_id": "j", "owner": "alice", "steps": []})
    # Only the in-memory fallback is consulted here; one record per id.
    assert len([r for r in store.recent("alice") if r["trace_id"] == "j"]) == 1


def test_the_finished_trace_replaces_the_live_one():
    class _Pipeline:
        def run(self, path, user_id=None, shelf=None):
            with step(registry.INGEST_LOAD, path=path):
                pass

            class _Stats:
                documents = chunks = entities = relations = extraction_failures = 1

            return _Stats()

    class _Cfg:
        class trace:  # noqa: N801 - mirrors settings.trace
            enabled = True
            include_text = True
            max_steps = 50
            max_preview_chars = 200

    store = TraceStore(None)
    run_traced(
        _Pipeline(), "a.pdf", "alice", None,
        job_id="job2", settings=_Cfg, trace_store=store,
    )
    assert store.get("job2", owner="alice")["status"] == "ok"


# ── the route relays it ──────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def _app():
    settings = Settings(
        api=APICfg(docs_enabled=False, rate_limit="1000/minute"),
        auth=AuthCfg(enabled=False),
    )
    secrets = Secrets(GRAPHRAG_ADMIN_KEY="k", GRAPHRAG_REDIS_URL="redis://127.0.0.1:6399/0")
    app = create_app(Container(settings, secrets))
    return app, TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def client(_app):
    app, c = _app
    app.state.job_store = JobStore()
    app.state.trace_store = TraceStore(None)
    c.headers.update({"X-User-Id": "alice"})
    yield c


def _sse(response) -> list[tuple[str, str]]:
    out, event = [], None
    for line in response.text.splitlines():
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:") and event:
            out.append((event, line[5:].strip()))
    return out


def test_someone_elses_job_is_unknown(client):
    client.app.state.job_store.set(JobStatus("j-other", status="running", owner="mallory"))
    assert client.get("/ingest/j-other/events").status_code == 404


def test_a_finished_job_streams_its_steps_its_status_then_done(client):
    client.app.state.job_store.set(
        JobStatus("j-done", status="done", chunks=12, owner="alice")
    )
    client.app.state.trace_store.save(
        {
            "trace_id": "j-done",
            "owner": "alice",
            "status": "ok",
            "steps": [
                {"id": "s1", "name": registry.INGEST_LOAD, "status": "ok"},
                {"id": "s2", "name": registry.INGEST_CHUNK, "status": "ok"},
            ],
        }
    )
    events = _sse(client.get("/ingest/j-done/events"))
    names = [e for e, _ in events]
    assert names == ["step", "step", "status", "done"]
    assert json.loads(events[2][1])["chunks"] == 12
    # The owner field is an ACL, never echoed.
    assert "owner" not in json.loads(events[2][1])


def test_a_running_job_streams_until_it_settles(client):
    jobs = client.app.state.job_store
    jobs.set(JobStatus("j-run", status="running", owner="alice"))

    def finish_soon():
        time.sleep(0.7)
        jobs.set(JobStatus("j-run", status="done", chunks=3, owner="alice"))

    threading.Thread(target=finish_soon, daemon=True).start()
    events = _sse(client.get("/ingest/j-run/events"))
    statuses = [json.loads(d)["status"] for e, d in events if e == "status"]
    assert statuses[0] == "running" and statuses[-1] == "done"
    assert events[-1][0] == "done"


class _FakeRedis:
    """Just the calls TraceStore makes."""

    def __init__(self):
        self.kv, self.lists = {}, {}

    def setex(self, key, ttl, value):
        self.kv[key] = value

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        return True

    def get(self, key):
        return self.kv.get(key)

    def lrange(self, key, start, end):
        return self.lists.get(key, [])[start : end + 1]

    def pipeline(self):
        redis = self

        class _Pipe:
            def lpush(self, key, value):
                redis.lists.setdefault(key, []).insert(0, value)

            def ltrim(self, key, start, end):
                redis.lists[key] = redis.lists.get(key, [])[start : end + 1]

            def expire(self, key, ttl):
                pass

            def execute(self):
                pass

        return _Pipe()


def test_a_running_ingest_is_listed_once_so_the_pipeline_page_can_follow_it():
    # Before: only finished runs were listed, so the pipeline page could never
    # open an upload while it was still being read.
    store = TraceStore(_FakeRedis())
    for _ in range(3):  # snapshots every few seconds
        store.save_live({"trace_id": "j", "owner": "alice", "pipeline": "ingest",
                         "status": "running", "steps": []})

    runs = store.recent("alice")
    assert [(r["trace_id"], r["status"]) for r in runs] == [("j", "running")]


def test_the_finished_row_replaces_the_running_one_in_the_list():
    store = TraceStore(_FakeRedis())
    store.save_live({"trace_id": "j", "owner": "alice", "pipeline": "ingest",
                     "status": "running", "steps": []})
    store.save({"trace_id": "j", "owner": "alice", "pipeline": "ingest",
                "status": "ok", "steps": []})

    assert [(r["trace_id"], r["status"]) for r in store.recent("alice")] == [("j", "ok")]
    assert store.get("j", owner="alice")["status"] == "ok"


def test_runs_are_listed_only_for_their_owner():
    store = TraceStore(_FakeRedis())
    store.save_live({"trace_id": "j", "owner": "alice", "status": "running", "steps": []})
    assert store.recent("bob") == []
