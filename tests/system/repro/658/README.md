# #658: `env` from server.json is not expanded in `build` paths

Issue: https://github.com/hudson-trading/slang-server/issues/658

The workspace is the reporter's `demo.zip` (`files.f`, `rtl/top.sv`). The test writes
`.slang/server.json` itself, because `env` must hold the absolute workspace path:

```json
{"env": {"SV_PROJECT_ROOT": "<workspace>"}, "build": "${SV_PROJECT_ROOT}/files.f"}
```

`files.f` references the source through the same variable: `$SV_PROJECT_ROOT/rtl/top.sv`.

## Observed

`tests/system/test_repro.py::test_658_env_from_server_json_in_build_path`, run against two
binaries in the CI-matching container:

| Binary | Result |
|---|---|
| v0.3.1 release (`slang-server-linux-x64`, latest release) | fails with the reporter's error |
| `main` at 26e94cd (plus the unrelated #640 fix), clang-21 release build | passes |

v0.3.1:

```
Error Notif: command file '${SV_PROJECT_ROOT}/files.f': No such file or directory
Error Notif: Failed to process build file: ${SV_PROJECT_ROOT}/files.f
```

`main`:

```
Notif: Using build file: <workspace>/files.f
Processed build file: <workspace>/files.f
Creating ServerDriver with 1 trees
Driver analysis found 0 diagnostics
```

So both levels expand on `main`: the `build` path and the `$SV_PROJECT_ROOT/rtl/top.sv` entry
inside the file list.

## Cause

Fixed by #565 ("Config: Load environment overrides in the server", 2026-10-23), which expands
config paths with `env` and passes it to slang's file-list expansion. v0.3.1 was released on
2026-10-19, before it, and is still the latest release. The fix ships in the next release; until
then, setting the variable in the environment that launches the editor works, as the reporter
found.

`ConfigTests.cpp` ("Config build paths expand environment variables without changing saved
configuration") covers the expansion as a unit test; this case guards the end-to-end path.

## Reproduce

```bash
gh release download v0.3.1 -R hudson-trading/slang-server -p slang-server-linux-x64.tar.gz
# extract slang-server into build/releases/v0.3.1/ inside the container volume, then:
scripts/ci/container.sh run bash -c 'uv run pytest -k test_658 tests/system/test_repro.py --binary build/releases/v0.3.1/slang-server'
scripts/ci/container.sh pytest clang-release -k test_658 tests/system/test_repro.py
```
