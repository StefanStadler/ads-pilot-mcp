"""Offline tests for hosting: transport selection, the confirm-token secret and logging."""

import json
import logging

import pytest
from fastmcp.exceptions import ToolError

from ads_pilot_mcp import hosting, server
from ads_pilot_mcp.config import ConfigError, Profile
from ads_pilot_mcp.server import create_server
from test_writes import DEMO, PAUSE, FakeAccount, call

SECRET = "s3cret-" + "x" * 40


# ---- transport selection -------------------------------------------------

def test_default_is_stdio():
    h = hosting.hosting_from_env({})
    assert h == hosting.Hosting("stdio", "127.0.0.1", 8080) and not h.http


def test_http_with_host_and_port():
    h = hosting.hosting_from_env({"ADS_PILOT_TRANSPORT": "HTTP", "ADS_PILOT_HOST": "0.0.0.0", "ADS_PILOT_PORT": "9000"})
    assert h == hosting.Hosting("http", "0.0.0.0", 9000) and h.http


def test_port_from_cloud_run():
    assert hosting.hosting_from_env({"ADS_PILOT_TRANSPORT": "http", "PORT": "8081"}).port == 8081
    assert hosting.hosting_from_env({"ADS_PILOT_PORT": "7000", "PORT": "8081"}).port == 7000


@pytest.mark.parametrize("env", [{"ADS_PILOT_TRANSPORT": "sse"}, {"PORT": "abc"}, {"PORT": "0"}, {"PORT": "70000"}])
def test_bad_settings_are_refused(env):
    with pytest.raises(ConfigError):
        hosting.hosting_from_env(env)


# ---- confirm secret ------------------------------------------------------

def test_random_secret_without_env():
    a, b = hosting.confirm_secret({}), hosting.confirm_secret({})
    assert len(a) == 32 and a != b


def test_secret_from_env():
    assert hosting.confirm_secret({"ADS_PILOT_CONFIRM_SECRET": SECRET}) == SECRET.encode()


def test_secret_required_in_http_mode():
    with pytest.raises(ConfigError, match="ADS_PILOT_CONFIRM_SECRET is not set"):
        hosting.confirm_secret({}, required=True)


def test_short_secret_is_refused():
    with pytest.raises(ConfigError, match="too short"):
        hosting.confirm_secret({"ADS_PILOT_CONFIRM_SECRET": "short"})


def make_server(tmp_path, account):
    profile = Profile("fjord", {"client_id": "x"}, default_customer_id=DEMO, allowed_customer_ids=frozenset({DEMO}))
    return create_server(profile, account, log_folder=tmp_path)


def test_token_from_one_instance_works_on_another_with_same_secret(monkeypatch, tmp_path):
    monkeypatch.setenv("ADS_PILOT_CONFIRM_SECRET", SECRET)
    account = FakeAccount()
    a, b = make_server(tmp_path, account), make_server(tmp_path, account)
    token = call(a, "set_status", **PAUSE)["confirm_token"]
    assert call(b, "set_status", **PAUSE, confirm=True, confirm_token=token)["mode"] == "executed"


def test_token_does_not_work_on_another_instance_without_secret(monkeypatch, tmp_path):
    monkeypatch.delenv("ADS_PILOT_CONFIRM_SECRET", raising=False)
    account = FakeAccount()
    a, b = make_server(tmp_path, account), make_server(tmp_path, account)
    token = call(a, "set_status", **PAUSE)["confirm_token"]
    with pytest.raises(ToolError, match="confirm_token"):
        call(b, "set_status", **PAUSE, confirm=True, confirm_token=token)
    assert all(validate_only for validate_only, *_ in account.mutations)


# ---- main(): which transport runs ----------------------------------------

class FakeServer:
    def __init__(self):
        self.runs = []

    def run(self, **kwargs):
        self.runs.append(kwargs)


@pytest.fixture
def started(monkeypatch, tmp_path):
    """Run main() with a fake profile and server; returns the run() calls."""
    for name in ("ADS_PILOT_TRANSPORT", "ADS_PILOT_HOST", "ADS_PILOT_PORT", "PORT", "ADS_PILOT_CONFIRM_SECRET",
                 "ADS_PILOT_LOG_FORMAT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ADS_PILOT_LOG_DIR", str(tmp_path))
    fake = FakeServer()
    monkeypatch.setattr(server, "load_profile", lambda: Profile("fjord", {"client_id": "x"}, default_customer_id=DEMO))
    monkeypatch.setattr(server, "create_server", lambda profile: fake)
    monkeypatch.setattr(server.log, "handlers", [])
    return fake


def test_main_runs_stdio_by_default(started, tmp_path):
    server.main()
    assert started.runs == [{"show_banner": False}]
    assert (tmp_path / "ads-pilot.log").is_file()


def test_main_runs_http_with_secret(started, monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("ADS_PILOT_TRANSPORT", "http")
    monkeypatch.setenv("PORT", "8081")
    monkeypatch.setenv("ADS_PILOT_CONFIRM_SECRET", SECRET)
    with caplog.at_level(logging.WARNING, logger="ads_pilot"):
        server.main()
    assert started.runs == [{"transport": "http", "host": "127.0.0.1", "port": 8081, "stateless_http": True,
                             "show_banner": False}]
    assert "no authentication" in caplog.text
    assert not (tmp_path / "ads-pilot.log").exists()  # stderr only in HTTP mode


def test_main_refuses_http_without_secret(started, monkeypatch):
    monkeypatch.setenv("ADS_PILOT_TRANSPORT", "http")
    with pytest.raises(SystemExit) as exit_info:
        server.main()
    assert exit_info.value.code == 1 and started.runs == []


def test_main_refuses_unknown_transport(started, monkeypatch):
    monkeypatch.setenv("ADS_PILOT_TRANSPORT", "carrier-pigeon")
    with pytest.raises(SystemExit):
        server.main()
    assert started.runs == []


# ---- logging -------------------------------------------------------------

def test_log_file_can_be_turned_off():
    assert hosting.log_file_enabled(hosting.Hosting(), {})
    assert not hosting.log_file_enabled(hosting.Hosting(), {"ADS_PILOT_LOG_FILE": "0"})
    assert not hosting.log_file_enabled(hosting.Hosting("http"), {})


def test_json_log_line_has_severity():
    record = logging.LogRecord("ads_pilot", logging.WARNING, __file__, 1, "hello %s", ("world",), None)
    line = json.loads(hosting.JsonFormatter().format(record))
    assert line["severity"] == "WARNING" and line["message"] == "hello world" and line["time"]
