# Copyright (C) 2026 Tobias Leingruber
# SPDX-License-Identifier: AGPL-3.0-only
"""How the server is hosted: stdio (default, local) or Streamable HTTP (e.g. on Cloud Run).

Settings come from environment variables:

    ADS_PILOT_TRANSPORT       stdio (default) or http
    ADS_PILOT_HOST            HTTP bind address, default 127.0.0.1
    ADS_PILOT_PORT / PORT     HTTP port, default 8080 (Cloud Run sets PORT)
    ADS_PILOT_CONFIRM_SECRET  key for confirm tokens, at least 32 characters; required for http
    ADS_PILOT_LOG_FORMAT      text (default) or json (one object per line, for Cloud Logging)
    ADS_PILOT_LOG_FILE        set to 0 to skip logs/ads-pilot.log in stdio mode
"""

from __future__ import annotations

import json
import logging
import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone

from .config import ConfigError

ENV_TRANSPORT = "ADS_PILOT_TRANSPORT"
ENV_HOST = "ADS_PILOT_HOST"
ENV_PORT = "ADS_PILOT_PORT"
ENV_CONFIRM_SECRET = "ADS_PILOT_CONFIRM_SECRET"
ENV_LOG_FORMAT = "ADS_PILOT_LOG_FORMAT"
ENV_LOG_FILE = "ADS_PILOT_LOG_FILE"

TRANSPORTS = ("stdio", "http")
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
MIN_SECRET_LENGTH = 32


@dataclass(frozen=True)
class Hosting:
    transport: str = "stdio"
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT

    @property
    def http(self) -> bool:
        return self.transport == "http"


def hosting_from_env(env: Mapping[str, str] | None = None) -> Hosting:
    """Read transport, host and port. Unknown values stop the start instead of guessing."""
    env = os.environ if env is None else env
    transport = (env.get(ENV_TRANSPORT) or "stdio").strip().lower()
    if transport not in TRANSPORTS:
        raise ConfigError(f"{ENV_TRANSPORT} must be one of {', '.join(TRANSPORTS)}, not '{transport}'.")
    host = (env.get(ENV_HOST) or DEFAULT_HOST).strip()
    raw_port = (env.get(ENV_PORT) or env.get("PORT") or str(DEFAULT_PORT)).strip()
    if not raw_port.isdigit() or not 0 < int(raw_port) < 65536:
        raise ConfigError(f"Invalid port '{raw_port}' (from {ENV_PORT} or PORT).")
    return Hosting(transport=transport, host=host, port=int(raw_port))


def confirm_secret(env: Mapping[str, str] | None = None, required: bool = False) -> bytes:
    """Key for the confirm_token HMAC.

    With ADS_PILOT_CONFIRM_SECRET set, tokens from a dry run stay valid across restarts and
    across instances that share the secret. Without it, a random key is used, so tokens are
    only valid while this process runs; fine for stdio, refused when required (HTTP).
    """
    env = os.environ if env is None else env
    value = env.get(ENV_CONFIRM_SECRET, "").strip()
    if not value:
        if required:
            raise ConfigError(f"{ENV_CONFIRM_SECRET} is not set. HTTP mode needs it, so confirm tokens "
                              f"work on every instance (e.g. generate one with: openssl rand -hex 32).")
        return secrets.token_bytes(32)
    if len(value) < MIN_SECRET_LENGTH:
        raise ConfigError(f"{ENV_CONFIRM_SECRET} is too short: use at least {MIN_SECRET_LENGTH} characters.")
    return value.encode()


def log_file_enabled(hosting: Hosting, env: Mapping[str, str] | None = None) -> bool:
    """logs/ads-pilot.log is written in stdio mode unless turned off; never in HTTP mode."""
    env = os.environ if env is None else env
    return not hosting.http and env.get(ENV_LOG_FILE, "1").strip().lower() not in ("0", "false", "no", "off")


def json_logs(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_LOG_FORMAT, "text").strip().lower() == "json"


class JsonFormatter(logging.Formatter):
    """One JSON object per line. Cloud Logging reads 'severity' and 'message' from it."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "severity": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)
