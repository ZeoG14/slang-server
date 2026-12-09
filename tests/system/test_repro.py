"""Black-box reproductions of reported failures, run against the real server binary.

Each test replays what an editor sends for one issue and asserts the server stays alive and
answers. Fixtures and the written-up proof for each case live in ``tests/system/repro/``.
"""

from __future__ import annotations

import asyncio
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


def make_vault_workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """Build a DesignSync-style workspace whose sources are symlinks into a vault.

    The vault sits outside the workspace and stores files under meaningless names, as a
    version-management system does.
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "abcd12345_7731").write_text("module foo;\nendmodule\n")
    workspace = tmp_path / "workspace"
    (workspace / "designs").mkdir(parents=True)
    os.symlink(vault / "abcd12345_7731", workspace / "designs" / "foo.sv")
    (workspace / "top.sv").write_text("module top;\n  foo u_foo();\nendmodule\n")
    return workspace


def write_config(workspace: pathlib.Path, config: str):
    """Write ``.slang/server.json`` for ``workspace``."""
    (workspace / ".slang").mkdir()
    (workspace / ".slang" / "server.json").write_text(config)


VAULT_CONFIGS = {
    "index": '{"index": [{"dirs": ["."]}]}',
    "build": '{"build": "files.f", "index": [{"dirs": ["."]}]}',
}


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.name != "posix", reason="creating symlinks needs privileges on Windows"
)
@pytest.mark.parametrize("config", sorted(VAULT_CONFIGS))
@pytest.mark.xfail(
    strict=True,
    reason="Unfixed: source paths are canonicalized, resolving symlinks. "
    "See tests/system/repro/372/README.md",
)
async def test_372_definition_keeps_workspace_symlink_path(
    my_options: Flags, tmp_path, config
):
    """#372: Go to Definition opened the vault file instead of the workspace symlink."""
    workspace = make_vault_workspace(tmp_path)
    (workspace / "files.f").write_text("designs/foo.sv\ntop.sv\n")
    write_config(workspace, VAULT_CONFIGS[config])
    async with run_server(my_options, str(workspace)) as client:
        top = open_file(client, workspace / "top.sv")
        result = await client.request(
            types.TEXT_DOCUMENT_DEFINITION,
            types.DefinitionParams(
                text_document=types.TextDocumentIdentifier(top),
                position=types.Position(line=1, character=3),
            ),
        )
        assert result, f"no definition; {client.failure_report()}"
        targets = [getattr(r, "target_uri", None) or r.uri for r in result]
        expected = uris.from_fs_path(str(workspace / "designs" / "foo.sv"))
        assert targets == [expected], f"{targets} != [{expected}]"


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.name != "posix", reason="creating symlinks needs privileges on Windows"
)
@pytest.mark.xfail(
    strict=True,
    reason="Unfixed: local includes resolve against the vault directory. "
    "See tests/system/repro/372/README.md",
)
async def test_372_local_include_from_symlinked_file(my_options: Flags, tmp_path):
    """#372: a local include inside a symlinked file is looked up next to the vault target."""
    workspace = make_vault_workspace(tmp_path)
    vault = tmp_path / "vault"
    (vault / "abcd12345_7731").write_text(
        '`include "foo_defs.svh"\nmodule foo;\nendmodule\n'
    )
    (vault / "efgh67890_1234").write_text("`define FOO_WIDTH 8\n")
    os.symlink(vault / "efgh67890_1234", workspace / "designs" / "foo_defs.svh")
    (workspace / "files.f").write_text("designs/foo.sv\ntop.sv\n")
    write_config(workspace, VAULT_CONFIGS["build"])
    async with run_server(my_options, str(workspace)) as client:
        await assert_responsive(client, open_file(client, workspace / "top.sv"))
        messages = [d.message for diags in client.diagnostics.values() for d in diags]
        missing = [m for m in messages if "foo_defs.svh" in m]
        assert not missing, f"{missing}; all diagnostics: {client.diagnostics}"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "workspace_name",
    [
        "547",  # a compile error from the build
        "547-newline-eof",  # the reporter's case: -Wnewline-eof and no trailing newline
    ],
)
async def test_547_build_diagnostics_reach_an_initialized_client(
    my_options: Flags, tmp_path, workspace_name
):
    """#547: diagnostics from the build file were published before the initialize response.

    vscode-languageclient only registers its publishDiagnostics handler after it receives the
    initialize response, so it drops anything sent earlier. This client records which side of
    the response each publication arrived on, so the test fails if the only copy of the build's
    diagnostics arrived before it.
    """
    workspace = copy_workspace(workspace_name, tmp_path)
    testbench = uris.from_fs_path(str(workspace / "Testbench.v"))
    async with run_server(my_options, str(workspace)) as client:
        for _ in range(100):
            if any(
                uri == testbench and answered and diagnostics
                for uri, answered, diagnostics in client.publications
            ):
                break
            await asyncio.sleep(0.05)
        early = [
            len(diagnostics)
            for uri, answered, diagnostics in client.publications
            if uri == testbench and not answered
        ]
        late = [
            len(diagnostics)
            for uri, answered, diagnostics in client.publications
            if uri == testbench and answered
        ]
        assert not early and late and late[-1] == 1, (
            "Testbench.v diagnostic counts published before the initialize response: "
            f"{early}; after it: {late}"
        )
