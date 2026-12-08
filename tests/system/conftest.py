import asyncio
import contextlib
import logging
import os
import pathlib
import signal
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any, AsyncGenerator, AsyncIterator, Dict, List, Type, Union

import pytest
import pytest_asyncio
from lsprotocol import types
from pygls import uris
from pygls.exceptions import JsonRpcMethodNotFound
from pygls.lsp.client import BaseLanguageClient
from pygls.protocol import LanguageServerProtocol

logger = logging.getLogger(__name__)
os.environ["SLANG_SERVER_TESTS"] = "YES"


def pytest_addoption(parser):
    parser.addoption(
        "--rr",
        action="store_true",
        default=False,
        help="Run server with rr",
    )

    parser.addoption(
        "--gdb",
        action="store",
        default=None,
        help="Run server with gdb. Will wait for the given number of seconds to attach before continuing",
    )

    parser.addoption(
        "--binary",
        default="build/bin/slang-server",
        help="Slang server binary",
    )


@dataclass
class Flags:
    rr: bool = False
    gdb: Union[int, None] = None
    binary: str = "build/bin/slang-server"


@pytest.fixture
def my_options(request) -> Flags:
    """
    Returns a dictionary or any structure with the custom flags/params
    you might need in tests.
    """
    return Flags(
        rr=request.config.getoption("--rr"),
        gdb=request.config.getoption("--gdb"),
        binary=request.config.getoption("--binary"),
    )


@pytest.fixture
def document_uri(tmp_path: pathlib.Path) -> str:
    return (tmp_path / "mymodule.sv").resolve().as_uri()


class LanguageClientProtocol(LanguageServerProtocol):
    """An extended protocol class with extra methods that are useful for testing."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self._notification_futures = {}

    def _handle_notification(self, method_name, params):
        if method_name == types.CANCEL_REQUEST:
            self._handle_cancel_notification(params.id)
            return

        future = self._notification_futures.pop(method_name, None)
        if future:
            future.set_result(params)

        try:
            handler = self._get_handler(method_name)
            self._execute_notification(handler, params)
        except (KeyError, JsonRpcMethodNotFound):
            logger.warning("Ignoring notification for unknown method '%s'", method_name)
        except Exception:
            logger.exception(
                "Failed to handle notification '%s': %s", method_name, params
            )

    def wait_for_notification(self, method: str, callback=None):
        future: Future = Future()
        if callback:

            def wrapper(future: Future):
                result = future.result()
                callback(result)

            future.add_done_callback(wrapper)

        self._notification_futures[method] = future
        return future

    def wait_for_notification_async(self, method: str):
        future = self.wait_for_notification(method)
        return asyncio.wrap_future(future)


stderr_log = logging.getLogger("[Server]")


async def stderr_readline(stop_event, reader, sink: List[str]):
    """Forward server stderr lines to the logger and keep them in ``sink``."""
    while not stop_event.is_set():
        header = await reader.readline()
        if not header:
            break
        line = header.decode("utf-8", errors="replace").rstrip()
        sink.append(line)
        stderr_log.info(line)


def stack_limiter(stack_limit_kb: int | None):
    """Return a ``preexec_fn`` that caps the child's stack, or ``None`` for no cap."""
    if stack_limit_kb is None or os.name != "posix":
        return None

    def apply():
        import resource

        limit = stack_limit_kb * 1024
        resource.setrlimit(resource.RLIMIT_STACK, (limit, limit))

    return apply


class SlangDoc:
    def __init__(self, client: "SlangClient", uri: str, text: str):
        self.client = client
        self.uri = uri
        self.text = text
        self.next_version = 1

    def positionFromOffset(self, offset: int) -> types.Position:
        line = 0
        character = 0
        for _line_no, line in enumerate(self.text.split("\n")):
            if offset <= len(line):
                character = offset
                break
            offset -= len(line) + 1
        return types.Position(line=_line_no, character=character)

    def onChange(self, changes: list[types.TextDocumentContentChangeEvent_Type1]):
        self.client.text_document_did_change(
            types.DidChangeTextDocumentParams(
                text_document=types.VersionedTextDocumentIdentifier(
                    uri=self.uri, version=self.next_version
                ),
                content_changes=changes,
            )
        )
        self.next_version += 1

    def append(self, text: str):
        # get pos from text
        pos = self.positionFromOffset(len(self.text))
        self.text += text
        self.onChange(
            [
                types.TextDocumentContentChangeEvent_Type1(
                    range=types.Range(start=pos, end=pos),
                    text=text,
                )
            ]
        )
        # partial updates


class SlangClient(BaseLanguageClient):
    """Language client used to drive test cases."""

    def __init__(
        self,
        protocol_cls: Type[LanguageClientProtocol] = LanguageClientProtocol,
        workspace_root: str | None = None,
        *args,
        **kwargs,
    ):
        super().__init__(
            "slang-server", "v1", *args, protocol_cls=protocol_cls, **kwargs
        )

        self.diagnostics: Dict[str, List[types.Diagnostic]] = {}
        """Used to hold any recieved diagnostics."""

        self.messages: List[types.ShowMessageParams] = []
        """Holds any received ``window/showMessage`` requests."""

        self.log_messages: List[types.LogMessageParams] = []
        """Holds any received ``window/logMessage`` requests."""

        self.workspace_root = workspace_root

        self.initialize_answered = False
        """Set once the ``initialize`` response has been received."""

        self.publications: List[tuple[str, bool, List[types.Diagnostic]]] = []
        """Every diagnostics publication, with whether it arrived after the initialize response."""

        self.stderr_lines: List[str] = []
        """Every line the server has written to stderr."""

        @self.feature(types.CLIENT_REGISTER_CAPABILITY)
        def register_capability(params: types.RegistrationParams):
            """Accept dynamic registrations such as file watchers."""
            return None

        @self.feature(types.TEXT_DOCUMENT_PUBLISH_DIAGNOSTICS)
        def publish_diagnostics(params: types.PublishDiagnosticsParams):
            """Keep the latest diagnostics published for each URI."""
            self.diagnostics[params.uri] = params.diagnostics
            self.publications.append(
                (params.uri, self.initialize_answered, params.diagnostics)
            )

    async def wait_for_notification(self, method: str):
        """Block until a notification with the given method is received.

        Parameters
        ----------
        method
           The notification method to wait for, e.g. ``textDocument/publishDiagnostics``
        """
        print(f"Waiting for notification {method}")
        return await self.protocol.wait_for_notification_async(method)

    def get_uri(self, rel_path: str) -> str | None:
        if self.workspace_root is None:
            raise ValueError(
                "No workspace root set for client, can't get uri from relative"
            )
        return uris.from_fs_path(pathlib.Path(self.workspace_root) / rel_path)

    def get_root_uri(self) -> str | None:
        if self.workspace_root is None:
            return None
        return uris.from_fs_path(self.workspace_root)

    async def start(self, options: Flags, stack_limit_kb: int | None = None):
        binary = options.binary
        args = []
        if options.rr:
            args = ["record", binary]
            binary = "rr"

        preexec_fn = stack_limiter(stack_limit_kb)
        if preexec_fn:
            await super().start_io(binary, *args, preexec_fn=preexec_fn)
        else:
            await super().start_io(binary, *args)

        if options.gdb:
            logger.warning(f"Run `gdb --pid {self._server.pid}`")
            logger.warning("Waiting for gdb to attach")
            await asyncio.sleep(int(options.gdb))

        self._stderr_log = asyncio.create_task(
            stderr_readline(self._stop_event, self._server.stderr, self.stderr_lines)
        )
        # breakpoint()
        self._async_tasks.append(self._stderr_log)

    def is_alive(self) -> bool:
        """Whether the server process is still running."""
        return self._server is not None and self._server.returncode is None

    def exit_status(self) -> str:
        """Describe how the server exited, naming the signal if it was killed by one."""
        if self._server is None:
            return "not started"
        code = self._server.returncode
        if code is None:
            return "running"
        if code >= 0:
            return f"exited with code {code}"
        try:
            return f"killed by {signal.Signals(-code).name}"
        except ValueError:
            return f"killed by signal {-code}"

    def failure_report(self) -> str:
        """Exit status plus the last stderr lines, for assertion messages."""
        tail = "\n".join(self.stderr_lines[-40:])
        return f"server {self.exit_status()}; last stderr lines:\n{tail}"

    async def request(self, method: str, params: Any = None, timeout: float = 60.0):
        """Send any request by method name and wait for its result.

        Raises ``AssertionError`` with the server's exit status and stderr as soon as
        the server dies, or if it does not answer within ``timeout`` seconds.
        """
        response = asyncio.ensure_future(
            self.protocol.send_request_async(method, params)
        )
        exited = asyncio.ensure_future(self._server.wait())
        done, _ = await asyncio.wait(
            {response, exited}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
        )
        await cancel_quietly(exited)
        if response in done:
            return response.result()
        await cancel_quietly(response)
        if exited in done:
            await self.drain_stderr()
            raise AssertionError(
                f"{method}: the server exited; {self.failure_report()}"
            )
        raise AssertionError(
            f"{method}: no answer in {timeout}s; {self.failure_report()}"
        )

    async def drain_stderr(self):
        """Give the stderr reader a moment to collect output written before an exit."""
        with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(self._stderr_log), timeout=1.0)

    async def initialize_workspace(self):
        """Send ``initialize`` and ``initialized`` as an editor would."""
        response = await self.request(
            types.INITIALIZE,
            types.InitializeParams(
                capabilities=types.ClientCapabilities(
                    text_document=types.TextDocumentClientCapabilities(
                        definition=types.DefinitionClientCapabilities(
                            link_support=True,
                        ),
                    ),
                ),
                root_uri=self.get_root_uri(),
            ),
        )
        assert response is not None, self.failure_report()
        self.initialize_answered = True
        self.initialized(types.InitializedParams())

    async def close(self):
        """Shut the server down, killing it if it crashes or stops responding."""
        with contextlib.suppress(Exception):
            if self.is_alive():
                await self.request(types.SHUTDOWN, None, timeout=30)
                self.exit(None)
        try:
            await asyncio.wait_for(self.stop(), 30)
        except asyncio.TimeoutError:
            self.kill()
            await self.stop()

    def kill(self):
        """Kill the server process if it is still running."""
        if self.is_alive():
            self._server.kill()

    def openText(self, uri: str, text: str):
        doc = SlangDoc(self, uri, text)
        self.text_document_did_open(
            types.DidOpenTextDocumentParams(
                types.TextDocumentItem(
                    uri=uri,
                    language_id="systemverilog",
                    version=0,
                    text=text,
                )
            )
        )
        return doc

    async def getDocDocumentSymbols(self, uri: str) -> list[types.DocumentSymbol]:
        return await self.text_document_document_symbol_async(
            types.DocumentSymbolParams(
                types.TextDocumentIdentifier(uri),
            )
        )


async def cancel_quietly(task: asyncio.Future):
    """Cancel ``task`` and wait for it so no cancelled work is left on the loop."""
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await task


@contextlib.asynccontextmanager
async def run_server(
    options: Flags,
    workspace_root: str | None = None,
    stack_limit_kb: int | None = None,
) -> AsyncIterator[SlangClient]:
    """Start and initialize a server, then always shut it down.

    Fails with the server's exit status and stderr if it died during the test.
    """
    client = SlangClient(workspace_root=workspace_root)
    await client.start(options, stack_limit_kb=stack_limit_kb)
    try:
        await client.initialize_workspace()
        yield client
        assert client.is_alive(), client.failure_report()
    finally:
        await client.close()


def pytest_configure(config):
    logging.getLogger("pygls.client").setLevel(logging.DEBUG)
    logging.getLogger().setLevel(logging.DEBUG)


@pytest_asyncio.fixture(scope="function")
async def client(my_options: Flags) -> AsyncGenerator[SlangClient, None]:
    """
    Happy path client handling initialize and shutdown.
    """
    async with run_server(my_options) as client:
        yield client
