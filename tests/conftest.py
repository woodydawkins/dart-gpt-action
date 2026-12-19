"""Independent application lifespans for local MCP exercises."""
import importlib
import sys

import pytest


@pytest.fixture
def local_server(monkeypatch):
    # Each SDK StreamableHTTPSessionManager can start only once. Restore
    # the original module for the existing session after the fixture.
    monkeypatch.delitem(sys.modules, "main", raising=False)
    return importlib.import_module("main")
