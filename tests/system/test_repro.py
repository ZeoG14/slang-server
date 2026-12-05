"""Black-box reproductions of reported failures, run against the real server binary.

Each test replays what an editor sends for one issue and asserts the server stays alive and
answers. Fixtures and the written-up proof for each case live in ``tests/system/repro/``.
"""

from __future__ import annotations

import os
import pathlib
import shutil

import pytest
from lsprotocol import types
from pygls import uris

from .conftest import Flags, SlangClient, run_server

REPRO_DIR = pathlib.Path(__file__).parent / "repro"
WHOLE_FILE = types.Range(
    start=types.Position(line=0, character=0),
    end=types.Position(line=100000, character=0),
)


def copy_workspace(issue: str, destination: pathlib.Path) -> pathlib.Path:
    """Copy a checked-in reproduction workspace so tests never modify it."""
    target = destination / "workspace"
    shutil.copytree(REPRO_DIR / issue / "workspace", target)
    return target.resolve()


def open_file(client: SlangClient, path: pathlib.Path) -> str:
    """Open ``path`` in the server and return its URI."""
    uri = uris.from_fs_path(str(path))
    client.openText(uri, path.read_text())
    return uri


async def assert_responsive(client: SlangClient, uri: str):
    """Fail unless the server still answers a basic request for ``uri``."""
    symbols = await client.request(
        types.TEXT_DOCUMENT_DOCUMENT_SYMBOL,
        types.DocumentSymbolParams(text_document=types.TextDocumentIdentifier(uri)),
    )
    assert symbols is not None, client.failure_report()


def macro_chain(depth: int) -> str:
    """Source where each of ``depth`` macros expands to the previous one."""
    defines = "".join(f"`define M{i} `M{i - 1}\n" for i in range(1, depth + 1))
    return (
        f"`define M0 deepest\n{defines}module stress_macro;\n"
        f"  logic deepest;\n  assign deepest = `M{depth};\nendmodule\n"
    )


@pytest.mark.asyncio
async def test_576_mutually_dependent_includes(my_options: Flags, tmp_path):
    """#576: opening packages that include each other crashed the server."""
    workspace = copy_workspace("576", tmp_path)
    async with run_server(my_options, str(workspace)) as client:
        uris_opened = [
            open_file(client, path) for path in sorted(workspace.glob("*.sv"))
        ]
        for uri in uris_opened:
            await assert_responsive(client, uri)


@pytest.mark.asyncio
async def test_525_long_uri_in_watched_file_change(my_options: Flags, tmp_path):
    """#525: a long URI in any message overflowed the stack while parsing it."""
    long_path = tmp_path.joinpath(*(["d"] * 8000), "deep.sv")
    async with run_server(my_options, str(tmp_path)) as client:
        client.workspace_did_change_watched_files(
            types.DidChangeWatchedFilesParams(
                changes=[
                    types.FileEvent(
                        uri=uris.from_fs_path(str(long_path)),
                        type=types.FileChangeType.Created,
                    )
                ]
            )
        )
        control = tmp_path / "control.sv"
        control.write_text("module control; endmodule\n")
        await assert_responsive(client, open_file(client, control))


@pytest.mark.asyncio
async def test_640_parameterized_class_in_active_design(my_options: Flags, tmp_path):
    """#640: inlay hints and hover threw on a parameterized class with a design loaded."""
    workspace = copy_workspace("640", tmp_path)
    source = workspace / "m.sv"
    async with run_server(my_options, str(workspace)) as client:
        await client.request(
            types.WORKSPACE_EXECUTE_COMMAND,
            types.ExecuteCommandParams(
                command="slang.setTopLevel", arguments=[str(source)]
            ),
        )
        uri = open_file(client, source)
        document = types.TextDocumentIdentifier(uri)
        await client.request(
            types.TEXT_DOCUMENT_INLAY_HINT,
            types.InlayHintParams(text_document=document, range=WHOLE_FILE),
        )
        await client.request(
            types.TEXT_DOCUMENT_HOVER,
            types.HoverParams(
                text_document=document, position=types.Position(line=1, character=12)
            ),
        )


@pytest.mark.asyncio
@pytest.mark.skipif(os.name != "posix", reason="needs POSIX rlimit for the stack cap")
@pytest.mark.xfail(
    strict=True,
    reason="Unfixed: macro expansion recursion overflows a 1 MiB stack. "
    "See tests/system/repro/macro-chain-stack/README.md",
)
async def test_macro_chain_with_windows_default_stack(my_options: Flags, tmp_path):
    """A workspace with a 4096-deep macro chain crashes a server whose stack is 1 MiB."""
    source = tmp_path / "chain.sv"
    source.write_text(macro_chain(4096))
    async with run_server(my_options, str(tmp_path), stack_limit_kb=1024) as client:
        await assert_responsive(client, open_file(client, source))


@pytest.mark.asyncio
async def test_658_env_from_server_json_in_build_path(my_options: Flags, tmp_path):
    """#658: ``env`` from server.json was not expanded in ``build`` or in its file list."""
    workspace = copy_workspace("658", tmp_path)
    build_file = workspace / "files.f"
    config_dir = workspace / ".slang"
    config_dir.mkdir()
    (config_dir / "server.json").write_text(
        '{"env": {"SV_PROJECT_ROOT": "%s"}, "build": "${SV_PROJECT_ROOT}/files.f"}'
        % workspace.as_posix()
    )
    async with run_server(my_options, str(workspace)) as client:
        await assert_responsive(client, open_file(client, workspace / "rtl" / "top.sv"))
        errors = [
            m.message for m in client.messages if m.type == types.MessageType.Error
        ]
        assert not errors, f"{errors}; {client.failure_report()}"
        for expected in (
            f"Processed build file: {build_file.as_posix()}",
            "Creating ServerDriver with 1 trees",
        ):
            assert any(expected in line for line in client.stderr_lines), (
                f"missing '{expected}'; {client.failure_report()}"
            )
