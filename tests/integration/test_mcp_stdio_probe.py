"""Tests for tools/mcp_stdio_probe.py, the CI check of the installed MCP server (#569).

The probe is driven as a subprocess. Contract: success exits 0 and prints a line
starting ``OK::mcp_stdio_probe``; every failure exits 1 and prints a line starting
``ERROR::<reason>``. One time limit covers the whole run, shutdown included.

Failing cases assert the reason as well as the exit code, because
``python <missing script>`` also exits non-zero.
"""

import json
import os
import re
import signal
import subprocess
import sys
import sysconfig
import time
from pathlib import Path

import pytest

PROBE = Path(__file__).resolve().parents[2] / "tools" / "mcp_stdio_probe.py"

TOOLS = ["octave_validate", "octave_write", "octave_eject", "octave_compile_grammar"]

# Time allowed on top of --timeout for interpreter start, imports and shutdown.
ALLOWANCE = 8.0
# A probe still running after this long is hung.
HARD_LIMIT = 40.0

# A raw JSON-RPC stdio server. Its one argument is a JSON file that says how it misbehaves.
FAKE_SERVER = """
import json, os, signal, subprocess, sys, time

with open(sys.argv[1]) as handle:
    cfg = json.load(handle)


def record(entry):
    with open(cfg["record"], "a") as handle:
        handle.write(json.dumps(entry) + "\\n")


record({"pid": os.getpid(), "marker": os.environ.get("PROBE_TEST_MARKER")})

if cfg["stubborn"]:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    child = subprocess.Popen(
        [sys.executable, "-c",
         "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(90)"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    record({"pid": child.pid})

for line in sys.stdin:
    message = json.loads(line)
    method = message.get("method")
    if "id" not in message or method == cfg["silent_at"]:
        continue
    reply = {"jsonrpc": "2.0", "id": message["id"]}
    if method == "initialize":
        reply["result"] = {
            "protocolVersion": message["params"]["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "stand-in-569", "version": "0"},
        }
        if cfg["no_server_info"]:
            del reply["result"]["serverInfo"]
    elif method == "tools/list":
        reply["result"] = {
            "tools": [{"name": n, "inputSchema": {"type": "object"}} for n in cfg["tools"]]
        }
        if cfg["paged"]:  # {cursor: index of the first tool on the page it asks for}
            tools = reply["result"]["tools"]
            cursors = [None, *cfg["paged"]]
            starts = [0, *cfg["paged"].values(), len(tools)]
            page = cursors.index((message.get("params") or {}).get("cursor"))
            reply["result"] = {"tools": tools[starts[page] : starts[page + 1]]}
            if page + 1 < len(cursors):
                reply["result"]["nextCursor"] = cursors[page + 1]
    elif method == "tools/call":
        record({"called": message["params"]["name"], "arguments": message["params"]["arguments"]})
        if cfg["call_mode"] == "rpc_error":
            reply["error"] = {"code": -32603, "message": "boom"}
        else:
            status = "error" if cfg["call_mode"] == "error_status" else "success"
            validation = {"invalid_schema": "INVALID", "unvalidated": "UNVALIDATED"}
            payload = {
                "status": status,
                "validation_status": validation.get(cfg["call_mode"], "VALIDATED"),
                "errors": [],
            }
            text = "not json" if cfg["call_mode"] == "not_json" else json.dumps(payload)
            content = [] if cfg["call_mode"] == "empty" else [{"type": "text", "text": text}]
            reply["result"] = {
                "content": content,
                "isError": cfg["call_mode"] == "is_error",
            }
    else:
        reply["result"] = {}
    time.sleep(cfg["delay"])
    print(json.dumps(reply), flush=True)
    if method == cfg["exit_after"]:
        sys.exit(0)

if cfg["stubborn"]:
    time.sleep(90)
"""


class FakeServer:
    """A fake server on disk, plus what it recorded while running."""

    def __init__(self, directory: Path, **behaviour):
        self.record = directory / "record.jsonl"
        config = {
            "record": str(self.record),
            "tools": TOOLS,
            "call_mode": "ok",
            "silent_at": None,
            "delay": 0,
            "stubborn": False,
            "no_server_info": False,
            "exit_after": None,
            "paged": None,
            **behaviour,
        }
        script = directory / "fake.py"
        script.write_text(FAKE_SERVER)
        config_file = directory / "config.json"
        config_file.write_text(json.dumps(config))
        self.command = [sys.executable, str(script), str(config_file)]

    def recorded(self, key: str) -> list:
        if not self.record.exists():
            return []
        entries = [json.loads(line) for line in self.record.read_text().splitlines()]
        return [entry[key] for entry in entries if key in entry]


@pytest.fixture
def workdir(tmp_path_factory) -> Path:
    # A neutral name: tmp_path embeds the test name, which could satisfy a reason check.
    return tmp_path_factory.mktemp("srv")


@pytest.fixture
def fake_server(workdir):
    servers = []

    def make(**behaviour) -> FakeServer:
        servers.append(FakeServer(workdir, **behaviour))
        return servers[-1]

    yield make

    for server in servers:
        for pid in server.recorded("pid"):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def run_probe(workdir: Path, *args: str, env: dict | None = None):
    """Run the probe. Output goes to files so a leaked server cannot hold a pipe open."""
    out_path, err_path = workdir / "stdout.txt", workdir / "stderr.txt"
    with out_path.open("w") as out, err_path.open("w") as err:
        started = time.monotonic()
        done = subprocess.run(
            [sys.executable, str(PROBE), *args],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            env={**os.environ, **(env or {})},
            cwd=workdir,
            timeout=HARD_LIMIT,
        )
        elapsed = time.monotonic() - started
    done.stdout, done.stderr = out_path.read_text(), err_path.read_text()
    done.elapsed = elapsed
    return done


def output_lines(result, prefix: str) -> list[str]:
    return [line for line in result.stdout.splitlines() if line.startswith(prefix)]


def assert_ok(result) -> None:
    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert output_lines(result, "OK::mcp_stdio_probe"), result.stdout
    assert not output_lines(result, "ERROR::"), result.stdout


def assert_error(result) -> str:
    """Assert the failure contract and return the reason text."""
    assert result.returncode == 1, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    errors = output_lines(result, "ERROR::")
    assert errors, f"no ERROR:: line, stdout={result.stdout!r}"
    assert not output_lines(result, "OK::"), result.stdout
    return "\n".join(line.removeprefix("ERROR::") for line in errors)


def is_timeout(reason: str) -> bool:
    return re.search(r"timed?[ _-]?out", reason, re.IGNORECASE) is not None


def assert_timed_out(result, limit: float, server: FakeServer) -> None:
    """The server started, and the probe waited the limit out, but not much longer."""
    assert is_timeout(assert_error(result))
    assert server.recorded("pid"), "the server never started"
    assert limit <= result.elapsed < limit + ALLOWANCE


def assert_gone(pids: list[int]) -> None:
    deadline = time.monotonic() + 3
    alive = list(pids)
    while alive and time.monotonic() < deadline:
        for pid in list(alive):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                alive.remove(pid)
        time.sleep(0.05)
    assert not alive, f"processes left running after the probe exited: {alive}"


def test_healthy_fake_server_passes_and_gets_the_environment(workdir, fake_server):
    """Control for the fakes, and the probe hands its own environment to the server."""
    server = fake_server()

    result = run_probe(workdir, "--timeout", "20", "--", *server.command, env={"PROBE_TEST_MARKER": "handed-on"})

    assert_ok(result)
    assert "stand-in-569" in output_lines(result, "OK::mcp_stdio_probe")[0]
    assert server.recorded("marker") == ["handed-on"]
    assert server.recorded("called") == ["octave_validate"]
    assert server.recorded("arguments")[0]["content"].strip(), "no document was sent"


def test_healthy_server_passes_when_no_timeout_is_given(workdir, fake_server):
    """The workflows omit --timeout, so the default limit must let a healthy server pass."""
    result = run_probe(workdir, "--", *fake_server().command)

    assert_ok(result)


def test_healthy_server_passes_without_apis_newer_than_the_anyio_floor(workdir, fake_server):
    """anyio.fail_at arrived in 4.15; the wheel allows 4.14.2."""
    loaded = workdir / "floor-loaded"
    (workdir / "sitecustomize.py").write_text(
        "import pathlib, types\n"
        "import anyio\n"
        "class FloorAPI(types.ModuleType):\n"
        "    def __getattribute__(self, name):\n"
        "        if name == 'fail_at':\n"
        "            raise AttributeError('anyio 4.14 has no fail_at')\n"
        "        return super().__getattribute__(name)\n"
        "anyio.__class__ = FloorAPI\n"
        f"pathlib.Path({str(loaded)!r}).touch()\n"
    )

    result = run_probe(workdir, "--", *fake_server().command, env={"PYTHONPATH": str(workdir)})

    assert loaded.exists(), "the stand-in for the older anyio was not loaded"
    assert_ok(result)


def test_client_that_cannot_be_imported_reports_a_reason(workdir, fake_server):
    (workdir / "mcp.py").write_text("raise ImportError('broken mcp client')\n")

    result = run_probe(workdir, "--", *fake_server().command, env={"PYTHONPATH": str(workdir)})

    assert "broken mcp client" in assert_error(result)


@pytest.mark.parametrize("arguments, named", [(["--timeout", "oops"], "timeout"), (["--bogus"], "--bogus")])
def test_bad_command_line_reports_a_reason(workdir, arguments, named):
    result = run_probe(workdir, *arguments)

    assert named in assert_error(result)


def test_missing_async_backend_reports_startup_failure(workdir, fake_server):
    (workdir / "sitecustomize.py").write_text("import sys\nsys.modules['anyio._backends._asyncio'] = None\n")

    result = run_probe(workdir, "--", *fake_server().command, env={"PYTHONPATH": str(workdir)})

    assert "asyncio" in assert_error(result)


def test_help_exits_zero(workdir):
    result = run_probe(workdir, "--help")

    assert result.returncode == 0, result.stderr
    assert "--timeout" in result.stdout


def test_c1_real_server_passes_with_the_default_command(workdir):
    scripts = sysconfig.get_path("scripts")
    assert (Path(scripts) / "octave-mcp-server").exists(), "octave-mcp-server is not installed"
    # A stand-in uv: if OCTAVE_MCP_SKIP_SYNC is lost on the way, the real server's
    # startup sync hits this instead of changing the environment under test.
    shim_dir = workdir / "bin"
    shim_dir.mkdir()
    uv_calls = workdir / "uv-calls.txt"
    shim = shim_dir / "uv"
    shim.write_text(f'#!/bin/sh\necho "$@" >> "{uv_calls}"\n')
    shim.chmod(0o755)

    result = run_probe(
        workdir,
        "--timeout",
        "30",
        env={
            "OCTAVE_MCP_SKIP_SYNC": "1",
            "DISABLED_TOOLS": "",
            "MCP_TRANSPORT": "stdio",
            "PATH": os.pathsep.join([str(shim_dir), scripts, os.environ["PATH"]]),
        },
    )

    assert_ok(result)
    # The bare server name: not the command name or a path that merely contains it.
    ok_line = output_lines(result, "OK::mcp_stdio_probe")[0]
    assert re.search(r"(?<![\w/-])octave-mcp(?![\w/-])", ok_line), ok_line
    assert not uv_calls.exists(), f"server ran uv: {uv_calls.read_text()}"


def test_c2_command_does_not_exist(workdir):
    result = run_probe(workdir, "--timeout", "20", "--", "octave-no-such-server-569")

    assert "octave-no-such-server-569" in assert_error(result)


def test_c3_server_crashes_on_import(workdir):
    script = workdir / "crash.py"
    script.write_text("import octave_mcp_no_such_module_569\n")

    result = run_probe(workdir, "--timeout", "20", "--", sys.executable, str(script))

    reason = assert_error(result)
    assert "initialize" in reason
    assert not is_timeout(reason), "a dead server must be reported as such, not waited out"


def test_c1_initialize_reply_without_server_info(workdir, fake_server):
    server = fake_server(no_server_info=True)

    result = run_probe(workdir, "--timeout", "20", "--", *server.command)

    reason = assert_error(result)
    assert "initialize" in reason
    assert not is_timeout(reason), reason


def test_c3_server_exits_after_initialize(workdir, fake_server):
    server = fake_server(exit_after="initialize")

    result = run_probe(workdir, "--timeout", "20", "--", *server.command)

    assert not is_timeout(assert_error(result)), "a dead server must not be waited out"
    assert server.recorded("pid"), "the server never started"


@pytest.mark.parametrize("missing", TOOLS)
def test_c4_a_tool_is_missing(workdir, fake_server, missing):
    present = [name for name in TOOLS if name != missing]
    server = fake_server(tools=present)

    result = run_probe(workdir, "--timeout", "20", "--", *server.command)

    reason = assert_error(result)
    assert missing in reason
    assert not [name for name in present if name in reason], reason


def test_c4_there_is_an_extra_tool(workdir, fake_server):
    server = fake_server(tools=[*TOOLS, "octave_surplus"])

    result = run_probe(workdir, "--timeout", "20", "--", *server.command)

    assert "octave_surplus" in assert_error(result)


def test_c4_a_tool_name_is_repeated(workdir, fake_server):
    server = fake_server(tools=[*TOOLS, "octave_write"])

    result = run_probe(workdir, "--timeout", "20", "--", *server.command)

    assert "octave_write" in assert_error(result)


def test_c4_a_tool_is_replaced_keeping_the_count(workdir, fake_server):
    server = fake_server(tools=[*TOOLS[:-1], "octave_renamed"])

    result = run_probe(workdir, "--timeout", "20", "--", *server.command)

    reason = assert_error(result)
    assert TOOLS[-1] in reason
    assert "octave_renamed" in reason


def test_c4_an_extra_tool_on_a_later_page_of_the_list(workdir, fake_server):
    server = fake_server(tools=[*TOOLS, "octave_surplus"], paged={"page-two": 2})

    result = run_probe(workdir, "--timeout", "20", "--", *server.command)

    reason = assert_error(result)
    assert "octave_surplus" in reason
    assert not [name for name in TOOLS if name in reason], reason


def test_c4_extra_tool_after_empty_cursor(workdir, fake_server):
    """A cursor is an opaque string: the empty string is not the end of the list."""
    server = fake_server(tools=[*TOOLS, "octave_surplus"], paged={"": 4})

    result = run_probe(workdir, "--timeout", "20", "--", *server.command)

    assert "octave_surplus" in assert_error(result)


def test_c4_an_extra_tool_on_a_third_page_of_the_list(workdir, fake_server):
    server = fake_server(tools=[*TOOLS, "octave_surplus"], paged={"page-two": 2, "page-three": 4})

    result = run_probe(workdir, "--timeout", "20", "--", *server.command)

    reason = assert_error(result)
    assert "octave_surplus" in reason
    assert not [name for name in TOOLS if name in reason], reason


@pytest.mark.parametrize("silent_at", ["initialize", "tools/list", "tools/call"])
def test_c5_server_stops_answering(workdir, fake_server, silent_at):
    server = fake_server(silent_at=silent_at)

    result = run_probe(workdir, "--timeout", "4", "--", *server.command)

    assert_timed_out(result, 4, server)
    assert_gone(server.recorded("pid"))


def test_c5_tools_list_timeout_is_not_reported_as_initialize(workdir, fake_server):
    server = fake_server(silent_at="tools/list")

    result = run_probe(workdir, "--timeout", "2", "--", *server.command)

    reason = assert_error(result)
    assert is_timeout(reason)
    assert "initialize" not in reason


def test_c5_timeout_names_pending_rpc(workdir, fake_server):
    server = fake_server(silent_at="tools/list")

    result = run_probe(workdir, "--timeout", "2", "--", *server.command)

    assert "tools/list" in assert_error(result)


def test_c5_silent_server_that_ignores_a_polite_stop(workdir, fake_server):
    """Ignores SIGTERM and closed stdin, and has a child that ignores SIGTERM too."""
    server = fake_server(silent_at="initialize", stubborn=True)

    result = run_probe(workdir, "--timeout", "4", "--", *server.command)

    assert_timed_out(result, 4, server)
    assert len(server.recorded("pid")) == 2
    assert_gone(server.recorded("pid"))


def test_c5_one_limit_covers_the_whole_run(workdir, fake_server):
    """Each answer is inside the limit; the three together are not."""
    server = fake_server(delay=3)

    result = run_probe(workdir, "--timeout", "5", "--", *server.command)

    assert_timed_out(result, 5, server)


def test_c5_server_answers_everything_then_refuses_to_stop(workdir, fake_server):
    """Either verdict is allowed; it must be consistent, in time and leave nothing behind."""
    server = fake_server(stubborn=True)

    result = run_probe(workdir, "--timeout", "6", "--", *server.command)

    assert result.returncode in (0, 1), f"stdout={result.stdout!r} stderr={result.stderr!r}"
    if result.returncode == 0:
        assert_ok(result)
    else:
        assert_error(result)
    assert result.elapsed < 6 + ALLOWANCE
    assert len(server.recorded("pid")) == 2
    assert_gone(server.recorded("pid"))


@pytest.mark.parametrize(
    "call_mode",
    [
        "is_error",
        "error_status",
        "rpc_error",
        "empty",
        "not_json",
        "invalid_schema",
        "unvalidated",
    ],
)
def test_c8_validate_answers_with_an_error(workdir, fake_server, call_mode):
    server = fake_server(call_mode=call_mode)

    result = run_probe(workdir, "--timeout", "20", "--", *server.command)

    reason = assert_error(result)
    assert "octave_validate" in reason
    assert not is_timeout(reason), reason
    assert server.recorded("called") == ["octave_validate"]
