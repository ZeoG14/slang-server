# Long macro chains overflow a 1 MiB stack

Found by the `[.stress]` suite (`tests/cpp/StressTests.cpp`, "Long macro expansion chains").
No upstream issue yet.

## Steps

A file where each macro expands to the previous one:

```systemverilog
`define M0 deepest
`define M1 `M0
...
`define M4096 `M4095
module stress_macro;
  logic deepest;
  assign deepest = `M4096;
endmodule
```

Open it with the process stack limited to 1 MiB (`ulimit -s 1024`), the default thread stack
on Windows.

## Observed (`main` at 26e94cd, clang-21 release build)

| Chain depth | 8 MiB stack | 1 MiB stack |
|---|---|---|
| 256 | passes | passes |
| 1024 | passes | passes |
| 4096 | passes | **SIGSEGV** |

The backtrace has about 1,180 frames of
`slang::parsing::Preprocessor::expandReplacementList` (`Preprocessor_macros.cpp:786`, recursing
at `:849`) above `ServerDriver::parseShallowTree` → `SlangDoc::getSyntaxTree` →
`ServerDriver::openDocument`, so each chain level costs roughly 880 bytes of stack.

## Black-box reproduction (real binary)

`tests/system/test_repro.py::test_macro_chain_with_windows_default_stack` starts the release
`slang-server` with `RLIMIT_STACK` at 1 MiB on a workspace that contains the 4096-deep file. The
server dies before answering `initialize`:

```
AssertionError: initialize: the server exited; server killed by SIGSEGV
...
INFO: Indexing 1 files
INFO: Workspace indexing...
INFO: Slang parsing and metadata indexing...
```

So the file does not even need to be opened: workspace indexing parses it at startup, and the
server crashes every time the editor starts it. The test is marked strict `xfail`, so it turns
red the moment a fix lands and the marker must be removed.

## Why it matters

- Slang limits include depth (`maxIncludeDepth`) and parser recursion (`maxRecursionDepth`) but
  has no limit on macro expansion depth.
- `JsonRpcServer` runs requests on a `std::thread` with the platform default stack: 8 MiB on
  Linux, 1 MiB on Windows. The same source can therefore crash the server on Windows and work on
  Linux.

## Possible fixes (not yet decided)

1. Add a macro expansion depth limit to slang's preprocessor, reported as a diagnostic.
2. Give the server's worker thread an explicit, larger stack on every platform.
