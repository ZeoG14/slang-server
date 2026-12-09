# #547: build diagnostics never reach VS Code until a config file changes

Issue: https://github.com/hudson-trading/slang-server/issues/547

## Preconditions

The config must compile something during `initialize`, for example a `build` file. Diagnostics
for files that are open later are published again on open, so the symptom shows for files the
user has not opened yet (the Problems panel stays empty).

## Steps

1. Workspace with `.slang/server.json` set to `{"build": "build.f"}`, `build.f` listing
   `Testbench.v`, and:

   ```systemverilog
   module Testbench;
     missing_dut dut();
   endmodule
   ```

2. Start the server and send `initialize`, then `initialized`, as an editor does.

## Cause

`getInitialize` calls `loadConfig()`, which compiles the build and calls
`diagClient->pushDiags()` before the initialize response is written. vscode-languageclient 9.0.1
(`lib/common/client.js`, `doInitialize`) only registers its `textDocument/publishDiagnostics`
handler after `connection.initialize()` resolves, so vscode-jsonrpc fires those notifications at
its unhandled-notification emitter and they are lost. `pushDiags()` has already cleared the dirty
set, so nothing is resent. A config change runs `loadConfig()` after initialization, which is why
diagnostics appear then. The LSP spec forbids these notifications before the initialize response.

The pygls client in this harness registers its handler before `initialize`, so it does receive
the early copy. The test therefore records which side of the initialize response each
publication arrived on, and treats a publication before it as lost.

## Observed

| Binary | Before the initialize response | After it |
|---|---|---|
| `main` at 26e94cd | 1 diagnostic | nothing (waited 5 s) |
| `fix/547-defer-initial-diagnostics` | nothing | 1 diagnostic |

The same holds for the reporter's case (`../547-newline-eof`: `-Wnewline-eof` and a `Testbench.v`
without a trailing newline, build file under `.slang/`).

`tests/system/test_repro.py::test_547_build_diagnostics_reach_an_initialized_client` (both
workspaces) fails on
`main` with:

```
AssertionError: Testbench.v diagnostic counts published before the initialize response: [1]; after it: []
```

and passes with the fix.
