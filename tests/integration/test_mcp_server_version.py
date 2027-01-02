"""The MCP server reports the octave-mcp package version in serverInfo (GH#584).

Each case starts a real server process and asks it with the mcp package's own
client, once over stdio and once over streamable HTTP.
"""

import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import anyio
import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Implementation

import octave_mcp

TRANSPORTS = ["stdio", "http"]
# The "+" suffix catches a server that trims the version.
MADE_UP_VERSION = "99.88.77+local.1"
TIMEOUT = 30
SERVER = ["-m", "octave_mcp.mcp.server"]
# Run before octave_mcp is imported: the process then finds no octave-mcp package metadata.
HIDE_METADATA = """
from importlib import metadata
discover = metadata.Distribution.discover
metadata.Distribution.discover = lambda **kwargs: (
    dist for dist in discover(**kwargs) if dist.metadata["Name"] != "octave-mcp"
)
"""
SERVER_WITHOUT_METADATA = [
    "-c",
    HIDE_METADATA + 'import runpy\nrunpy.run_module("octave_mcp.mcp.server", run_name="__main__", alter_sys=True)',
]


def server_env() -> dict[str, str]:
    # Without the skip, a server started from a checkout runs `uv sync`.
    return {**os.environ, "OCTAVE_MCP_SKIP_SYNC": "1"}


async def initialize(read, write) -> Implementation:
    async with ClientSession(read, write) as session:
        return (await session.initialize()).serverInfo


async def ask_stdio(env: dict[str, str], server: list[str]) -> Implementation:
    params = StdioServerParameters(command=sys.executable, args=[*server, "--transport", "stdio"], env=env)
    with anyio.fail_after(TIMEOUT):
        async with stdio_client(params) as (read, write):
            return await initialize(read, write)


@contextmanager
def http_server(env: dict[str, str], log: Path, server: list[str]) -> Iterator[str]:
    """Run the HTTP server on a free local port and yield its base URL."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    command = [sys.executable, *server, "--transport", "http", "--host", "127.0.0.1", "--port", str(port)]
    with log.open("wb") as output:
        process = subprocess.Popen(command, env=env, stdout=output, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + TIMEOUT
            while True:
                assert process.poll() is None, f"HTTP server exited: {log.read_text(errors='replace')}"
                assert time.monotonic() < deadline, f"HTTP server not ready: {log.read_text(errors='replace')}"
                try:
                    if httpx.get(f"{url}/health", trust_env=False, timeout=1).status_code == 200:
                        break
                except httpx.TransportError:
                    time.sleep(0.05)
            yield url
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


async def ask_http(url: str) -> Implementation:
    with anyio.fail_after(TIMEOUT):
        async with httpx.AsyncClient(trust_env=False) as http_client:
            async with streamable_http_client(f"{url}/mcp", http_client=http_client) as (read, write, _):
                return await initialize(read, write)


def server_info(transport: str, env: dict[str, str], tmp_path: Path, server: list[str] = SERVER) -> Implementation:
    if transport == "stdio":
        return anyio.run(ask_stdio, env, server)
    with http_server(env, tmp_path / "server.log", server) as url:
        return anyio.run(ask_http, url)


@pytest.fixture(scope="module", params=TRANSPORTS)
def installed_server_info(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Implementation:
    return server_info(request.param, server_env(), tmp_path_factory.mktemp(request.param))


def test_reports_the_package_version(installed_server_info: Implementation) -> None:
    assert installed_server_info.version == octave_mcp.__version__


def test_reports_the_server_name(installed_server_info: Implementation) -> None:
    assert installed_server_info.name == "octave-mcp"


@pytest.mark.parametrize("transport", TRANSPORTS)
def test_version_follows_the_package(transport: str, tmp_path: Path) -> None:
    # Metadata found earlier on the path wins, so this is the package version the server sees.
    dist_info = tmp_path / "metadata" / f"octave_mcp-{MADE_UP_VERSION}.dist-info"
    dist_info.mkdir(parents=True)
    (dist_info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: octave-mcp\nVersion: {MADE_UP_VERSION}\n")
    env = server_env()
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(dist_info.parent), env.get("PYTHONPATH")]))

    package = subprocess.run(
        [sys.executable, "-c", "import octave_mcp; print(octave_mcp.__version__)"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=TIMEOUT,
    )
    assert package.stdout.strip() == MADE_UP_VERSION, "the made-up package version did not take effect"

    assert server_info(transport, env, tmp_path).version == MADE_UP_VERSION


@pytest.mark.parametrize("transport", TRANSPORTS)
def test_reports_the_fallback_without_package_metadata(transport: str, tmp_path: Path) -> None:
    env = server_env()
    package = subprocess.run(
        [sys.executable, "-c", HIDE_METADATA + "import octave_mcp; print(octave_mcp.__version__)"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=TIMEOUT,
    )
    assert package.stdout.strip() == "0.0.0.dev", "the package metadata is still visible"

    assert server_info(transport, env, tmp_path, SERVER_WITHOUT_METADATA).version == "0.0.0.dev"
