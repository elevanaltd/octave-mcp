#!/usr/bin/env python3
"""Check that an MCP stdio server starts, lists the OCTAVE tools and validates a document.

Usage: python tools/mcp_stdio_probe.py [--timeout SECONDS] [-- COMMAND ARGS...]

Exit 0 with a line starting ``OK::mcp_stdio_probe``, or exit 1 with ``ERROR::<reason>``.
Uses only the ``mcp`` client, so it says nothing that octave_mcp itself could fake.
"""

import argparse
import json
import os
import sys
from collections import Counter
from typing import NoReturn

try:
    import anyio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.types import PaginatedRequestParams, TextContent
except Exception as exc:
    print(f"ERROR::cannot import the mcp client: {' '.join(f'{type(exc).__name__}: {exc}'.split())}")
    sys.exit(1)

TOOLS = ["octave_validate", "octave_write", "octave_eject", "octave_compile_grammar"]
DOCUMENT = '===PROBE===\nMETA:\n  TYPE::PROBE\n  VERSION::"1.0"\n===END===\n'


def describe(exc: BaseException) -> str:
    while isinstance(exc, BaseExceptionGroup):
        exc = exc.exceptions[0]
    return " ".join(f"{type(exc).__name__}: {exc}".split())


async def exchange(session: ClientSession, progress: dict[str, str]) -> tuple[bool, str]:
    progress["stage"] = "initialize"
    info = await session.initialize()

    progress["stage"] = "tools/list"
    names: list[str] = []
    cursor = None
    while True:  # the run's time limit ends a list that never stops paging
        page = await session.list_tools(params=PaginatedRequestParams(cursor=cursor) if cursor is not None else None)
        names += [tool.name for tool in page.tools]
        cursor = page.nextCursor
        if cursor is None:
            break
    missing = [name for name in TOOLS if name not in names]
    unexpected = list((Counter(names) - Counter(TOOLS)).elements())
    if missing or unexpected:
        problems = [f"missing {name}" for name in missing] + [f"unexpected {name}" for name in unexpected]
        return False, f"tools/list: {', '.join(problems)}"

    progress["stage"] = "octave_validate"
    result = await session.call_tool("octave_validate", {"content": DOCUMENT, "schema": "META"})
    content = result.content[0]
    text = content.text if isinstance(content, TextContent) else ""
    payload = {} if result.isError else json.loads(text)
    if payload.get("status") != "success" or payload.get("validation_status") != "VALIDATED":
        return False, f"octave_validate: {' '.join(text.split())}"

    server = info.serverInfo
    return True, f"server={server.name} version={server.version} protocol={info.protocolVersion}"


async def probe(command: list[str], timeout: float) -> tuple[bool, str]:
    deadline = anyio.current_time() + timeout
    progress = {"stage": "start"}
    outcomes: list[tuple[bool, str]] = []  # the last one is the verdict
    # The server gets this process's environment, not the client's small default set.
    params = StdioServerParameters(command=command[0], args=command[1:], env=dict(os.environ))
    try:
        async with stdio_client(params) as (read, write):
            # The time limit sits inside stdio_client, so that running out of time
            # does not cancel the client's own shutdown of the server.
            try:
                with anyio.fail_after(deadline - anyio.current_time()):
                    async with ClientSession(read, write) as session:
                        outcomes.append(await exchange(session, progress))
            except TimeoutError:
                if not outcomes:
                    outcomes.append((False, f"timed out after {timeout:g}s during {progress['stage']}"))
    except Exception as exc:
        if not outcomes or outcomes[-1][0]:
            outcomes.append((False, f"{progress['stage']} with {command[0]}: {describe(exc)}"))
    return outcomes[-1] if outcomes else (False, f"{progress['stage']}: the server connection ended")


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        print(f"ERROR::{message}")
        sys.exit(1)


def main() -> int:
    parser = Parser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--timeout", type=float, default=30.0, help="seconds for the whole run")
    parser.add_argument("command", nargs="*", help="server command (default: octave-mcp-server)")
    args = parser.parse_args()

    try:
        ok, detail = anyio.run(probe, args.command or ["octave-mcp-server"], args.timeout)
    except Exception as exc:
        ok, detail = False, describe(exc)
    print(f"OK::mcp_stdio_probe {detail}" if ok else f"ERROR::{detail}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
