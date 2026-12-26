"""命令入口必须随 Python 包一起安装，源码入口仍供 ASGI 和 FastMCP 使用。"""

import tomllib
from importlib.metadata import EntryPoint
from pathlib import Path
from unittest.mock import Mock

import pytest

import server
from fastpospal.mcp import mcp


@pytest.mark.parametrize(
    ("host", "port", "expected_host", "expected_port"),
    [(None, None, "127.0.0.1", 8000), ("localhost", "8123", "localhost", 8123)],
)
def test_console_entrypoint(monkeypatch, host, port, expected_host, expected_port):
    project = Path(__file__).resolve().parents[1] / "pyproject.toml"
    target = tomllib.loads(project.read_text(encoding="utf-8"))["project"]["scripts"]["fastpospal"]
    entry = EntryPoint(name="fastpospal", value=target, group="console_scripts")
    assert entry.module.startswith("fastpospal.")
    assert entry.load() is server.main
    assert server.mcp is mcp

    for key, value in (("MCP_HOST", host), ("MCP_PORT", port)):
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    run = Mock()
    monkeypatch.setattr(mcp, "run", run)
    entry.load()()
    run.assert_called_once_with(transport="http", host=expected_host, port=expected_port)
