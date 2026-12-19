"""Independent application lifespans for local MCP exercises."""
import importlib
import sys
import os
import socket

import pytest


# Never inherit live alert destinations, startup activity or credentials from .env.
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
for option in ("ALERT_TOKEN", "ALERT_WEBHOOK_URL", "EVENT_DIR", "STARTUP_CHECKS",
               "CIRCUIT_BREAKER", "TRACE_PHASES"):
    os.environ.pop("KCPA_" + option, None)
for option in ("RENDER", "RENDER_INSTANCE_ID", "RENDER_GIT_COMMIT"):
    os.environ.pop(option, None)


@pytest.fixture(autouse=True)
def local_only(monkeypatch):
    resolve = socket.getaddrinfo

    def checked(host, *args, **kwargs):
        if host not in ("localhost", "127.0.0.1", "::1"):
            raise AssertionError("unexpected external connection")
        return resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", checked)


@pytest.fixture
def local_server(monkeypatch):
    # Each SDK StreamableHTTPSessionManager can start only once. Restore
    # the original module for the existing session after the fixture.
    monkeypatch.delitem(sys.modules, "main", raising=False)
    return importlib.import_module("main")
