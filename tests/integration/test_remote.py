from __future__ import annotations

from typing import Any

from littleos.cloud.remote import RemoteRunner
from littleos.logging import utc_now

from tests.conftest import make_ctx, write_project


class FakeRemoteAdapter:
    def __init__(self) -> None:
        self.started: dict[str, Any] | None = None
        self.active = True
        self.record: dict[str, Any] = {}
        self.terminated: list[str] = []
        self.log_text = "hello\nworld\n"

    def start_build(self, build_id: str, request: dict[str, Any]) -> None:
        self.started = {"build_id": build_id, **request}

    def status(self, build_id: str) -> dict[str, Any]:
        return {"active": self.active, "record": self.record}

    def read_log(self, build_id: str, offset: int, limit: int) -> dict[str, Any]:
        data = self.log_text.encode()[offset : offset + limit]
        return {
            "text": data.decode(),
            "next_offset": offset + len(data),
            "eof": offset + len(data) >= len(self.log_text.encode()),
        }

    def terminate_build(self, build_id: str, *, kill: bool) -> None:
        self.terminated.append("kill" if kill else "term")

    def list_active_builds(self) -> list[str]:
        return []

    def idle_state(self) -> dict[str, Any]:
        return {"enabled": True}

    def prepare(self, config_b64: str) -> None:
        return None


def test_remote_lifecycle(repo, complete_device, monkeypatch):
    write_project(
        repo,
        {"build": {"cancel_grace_seconds": 1, "heartbeat_stale_seconds": 1}},
    )
    ctx = make_ctx(repo)
    ctx.state.ensure_dirs()
    ctx.state.save_source_lock(
        {
            "schema_version": 1,
            "created_at": utc_now(),
            "manifest_url": "https://example.invalid/manifest",
            "manifest_branch": None,
            "manifest_revision": "refs/tags/x",
            "manifest_commit": "abc",
            "projects": {"platform/build": "deadbeef"},
            "dirty": False,
        }
    )
    adapter = FakeRemoteAdapter()
    runner = RemoteRunner(ctx, adapter=adapter)
    result = runner.start_build(
        device_profile=complete_device,
        lunch_target="aosp_testdevice-userdebug",
        jobs=4,
        detach=True,
    )
    build_id = result["build_id"]
    assert adapter.started is not None
    record = ctx.state.load_build(build_id)
    assert record.mode == "remote"
    assert record.status == "running"

    adapter.record = {"heartbeat_epoch": record.heartbeat_epoch}
    assert runner.effective_status(record, stale_seconds=180) == "running"

    logs = runner.logs(build_id, since_offset=0)
    assert logs["text"].startswith("hello")

    runner.cancel(build_id)
    assert "term" in adapter.terminated

    adapter.active = True
    second = runner.start_build(
        device_profile=complete_device,
        lunch_target="aosp_testdevice-userdebug",
        jobs=4,
        detach=True,
    )
    second_record = ctx.state.load_build(second["build_id"])
    adapter.active = False
    assert runner.effective_status(second_record, stale_seconds=180) == "interrupted"
    assert second_record.error_code == "BUILD_LOST"
