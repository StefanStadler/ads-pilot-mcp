"""Tenant isolation of the change log and profile sources. Offline, with the fake account of test_extended."""

import json

import pytest
from fastmcp.exceptions import ToolError

from ads_pilot_mcp.changelog import FileChangeLog
from ads_pilot_mcp.config import DEFAULT_TENANT, ConfigError, Profile, YamlProfileSource, load_profile
from ads_pilot_mcp.server import create_server
from test_extended import DEMO, FakeAccount, call

PAUSE = {"object_type": "keyword", "ids": ["111~222"], "status": "PAUSED"}


class MemoryChangeLog:
    """A second implementation of the contract, to show create_server takes any ChangeLog."""

    def __init__(self):
        self.entries = []

    def append(self, tenant_id, entries):
        self.entries += [{**e, "tenant_id": tenant_id} for e in entries]

    def recent(self, tenant_id, limit):
        return [e for e in reversed(self.entries) if e["tenant_id"] == tenant_id][:limit]

    def get(self, tenant_id, change_id):
        return next((e for e in self.entries if e["tenant_id"] == tenant_id and e["change_id"] == change_id), None)


def server_for(tenant, account, tmp_path, change_log=None):
    # Same profile name for both tenants on purpose: only the tenant tells them apart.
    profile = Profile("fjord", {"client_id": "x"}, default_customer_id=DEMO, allowed_customer_ids=frozenset({DEMO}),
                      tenant_id=tenant)
    return create_server(profile, account, log_folder=tmp_path, change_log=change_log)


def execute_pause(server):
    token = call(server, "set_status", **PAUSE)["confirm_token"]
    return call(server, "set_status", **PAUSE, confirm=True, confirm_token=token)["changes"][0]["change_id"]


# ---- the file implementation ------------------------------------------------------

def test_file_log_keeps_tenants_apart(tmp_path):
    log = FileChangeLog(tmp_path / "changes.jsonl")
    log.append("a", [{"change_id": "a1"}, {"change_id": "a2"}])
    log.append("b", [{"change_id": "b1"}])
    assert [e["change_id"] for e in log.recent("a", 10)] == ["a2", "a1"]  # newest first
    assert [e["change_id"] for e in log.recent("b", 10)] == ["b1"]
    assert [e["change_id"] for e in log.recent("a", 1)] == ["a2"]
    assert log.get("a", "a1")["tenant_id"] == "a"
    assert log.get("b", "a1") is None and log.get("a", "b1") is None
    assert log.recent("c", 10) == [] and log.get("c", "a1") is None


def test_file_log_reads_old_lines_as_default_tenant(tmp_path):
    path = tmp_path / "changes.jsonl"
    path.write_text(json.dumps({"change_id": "old1", "profile": "fjord"}) + "\n\n")
    log = FileChangeLog(path)
    log.append("a", [{"change_id": "a1"}])
    assert [e["change_id"] for e in log.recent(DEFAULT_TENANT, 10)] == ["old1"]
    assert log.get(DEFAULT_TENANT, "old1") == {"change_id": "old1", "profile": "fjord"}  # read as written
    assert log.get("a", "old1") is None


def test_append_stores_the_given_tenant_not_the_entry_field(tmp_path):
    log = FileChangeLog(tmp_path / "changes.jsonl")
    log.append("a", [{"change_id": "x1", "tenant_id": "b"}])
    assert log.get("a", "x1")["tenant_id"] == "a" and log.get("b", "x1") is None


def test_missing_file_is_empty(tmp_path):
    log = FileChangeLog(tmp_path / "nothing" / "changes.jsonl")
    assert log.recent("a", 5) == [] and log.get("a", "x") is None


# ---- through the tools ------------------------------------------------------------------

@pytest.mark.parametrize("memory", [False, True], ids=["file", "memory"])
def test_recent_changes_shows_only_own_tenant(tmp_path, memory):
    account, store = FakeAccount(), (MemoryChangeLog() if memory else None)
    a, b = server_for("a", account, tmp_path, store), server_for("b", account, tmp_path, store)
    change_id = execute_pause(a)
    assert [c["change_id"] for c in call(a, "recent_changes")["changes"]] == [change_id]
    assert call(b, "recent_changes")["changes"] == []


@pytest.mark.parametrize("memory", [False, True], ids=["file", "memory"])
def test_revert_of_other_tenants_change_is_not_found(tmp_path, memory):
    account, store = FakeAccount(), (MemoryChangeLog() if memory else None)
    a, b = server_for("a", account, tmp_path, store), server_for("b", account, tmp_path, store)
    change_id = execute_pause(a)
    account.status = "PAUSED"
    mutations = len(account.mutations)

    with pytest.raises(ToolError) as foreign:
        call(b, "revert_change", change_id=change_id)
    with pytest.raises(ToolError) as unknown:
        call(b, "revert_change", change_id="000000000000")
    # Same answer as for an ID that does not exist anywhere: nothing reveals that it exists.
    assert str(foreign.value).replace(change_id, "ID") == str(unknown.value).replace("000000000000", "ID")
    assert "No change with change_id" in str(foreign.value)
    assert len(account.mutations) == mutations  # not even a dry run reached Google

    assert call(a, "revert_change", change_id=change_id)["mode"] == "dry_run"  # the owner still can


def test_local_server_still_writes_the_jsonl_file(tmp_path):
    server = server_for(DEFAULT_TENANT, FakeAccount(), tmp_path)
    change_id = execute_pause(server)
    entry = json.loads((tmp_path / "changes.jsonl").read_text().splitlines()[-1])
    assert entry["change_id"] == change_id and entry["tenant_id"] == DEFAULT_TENANT


# ---- profiles ---------------------------------------------------------------------------

def test_yaml_source_serves_only_the_local_tenant(tmp_path, monkeypatch):
    (tmp_path / "p.yaml").write_text("auth:\n  client_id: x\n")
    monkeypatch.setenv("ADS_PILOT_PROFILES_DIR", str(tmp_path))
    monkeypatch.setenv("ADS_PILOT_PROFILE", "p")
    assert load_profile().tenant_id == DEFAULT_TENANT
    assert YamlProfileSource().get(DEFAULT_TENANT, "p").name == "p"
    with pytest.raises(ConfigError, match="only serve the tenant 'local'"):
        YamlProfileSource().get("acme", "p")
