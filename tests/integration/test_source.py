from __future__ import annotations

import os

import pytest
from littleos.errors import LittleOSError
from littleos.source.service import SourceService

from tests.conftest import make_ctx, write_project

FAKE_REPO = """#!/usr/bin/env python3
import os
import pathlib
import sys

args = sys.argv[1:]
if not args:
    sys.exit(2)
if args[0] == "init":
    pathlib.Path(".repo/manifests").mkdir(parents=True, exist_ok=True)
    pathlib.Path(".repo/manifests/HEAD").write_text("abc123\\n")
elif args[0] == "sync":
    revision = os.environ.get("FAKE_SYNC_FAIL", "0")
    sys.exit(int(revision))
elif args[0] == "status":
    if os.environ.get("FAKE_DIRTY") == "1":
        print(" M modified-file")
elif args[0] == "forall":
    revision = os.environ.get("FAKE_REV", "deadbeef")
    print("platform/build\\t" + revision)
    print("device/test\\tcafebabe")
sys.exit(0)
"""

FAKE_GIT = """#!/usr/bin/env python3
import sys
if "rev-parse" in sys.argv:
    print("manifestcommit")
sys.exit(0)
"""


@pytest.fixture
def fake_tools(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, content in (("repo", FAKE_REPO), ("git", FAKE_GIT)):
        path = bindir / name
        path.write_text(content)
        path.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    return bindir


def test_source_sync_lock_status_verify(repo, fake_tools, monkeypatch):
    write_project(
        repo,
        {
            "android": {"manifest_revision": "refs/tags/android-14.0.0_r1"},
            "source": {"sync_retries": 0, "sync_retry_backoff_seconds": 0},
        },
    )
    monkeypatch.setenv("FAKE_REV", "deadbeef")
    ctx = make_ctx(repo)
    service = SourceService(ctx)
    result = service.sync()
    assert result["lock"]["manifest_commit"] == "manifestcommit"
    assert result["lock"]["projects"]["platform/build"] == "deadbeef"
    status = service.status()
    assert status["initialized"] is True
    assert status["dirty"] is False
    assert service.verify()["drift"] == []

    monkeypatch.setenv("FAKE_REV", "baddad")
    with pytest.raises(LittleOSError) as exc:
        service.verify()
    assert exc.value.code == "SOURCE_SYNC_FAILED"


def test_dirty_source_refuses_sync(repo, fake_tools, monkeypatch):
    write_project(repo, {"android": {"manifest_revision": "refs/tags/x"}})
    monkeypatch.setenv("FAKE_DIRTY", "1")
    ctx = make_ctx(repo)
    service = SourceService(ctx)
    service.init()
    with pytest.raises(LittleOSError) as exc:
        service.sync()
    assert exc.value.code == "SOURCE_DIRTY"


def test_sync_requires_revision(repo, fake_tools):
    ctx = make_ctx(repo)
    with pytest.raises(LittleOSError) as exc:
        SourceService(ctx).sync()
    assert exc.value.code == "CONFIG_INCOMPLETE"
