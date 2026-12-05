# #372: Go to Definition opens the vault target instead of the workspace symlink

Issue: https://github.com/hudson-trading/slang-server/issues/372

Version-management systems such as DesignSync populate a workspace with symlinks into a
read-only vault outside it, where files have meaningless names. Locations the server reports
point into the vault instead of at the workspace path the user opened.

## Steps

`tests/system/test_repro.py::test_372_definition_keeps_workspace_symlink_path` builds:

```
vault/abcd12345_7731          module foo; endmodule   (real file, outside the workspace)
workspace/designs/foo.sv  ->  ../../vault/abcd12345_7731
workspace/top.sv              module top; foo u_foo(); endmodule
workspace/files.f             designs/foo.sv, top.sv
```

It opens `top.sv` and requests `textDocument/definition` on `foo`, with two configurations:

- `index`: `{"index": [{"dirs": ["."]}]}`
- `build`: the same index plus `"build": "files.f"`, matching the reporter's file-list setup

## Observed (`main` at 26e94cd, clang-21 release build)

Both configurations return the vault file:

```
['file:///.../vault/abcd12345_7731'] != ['file:///.../workspace/designs/foo.sv']
```

The test is a strict `xfail`, so it turns red once a fix lands.

### Local includes break too

`test_372_local_include_from_symlinked_file` adds `` `include "foo_defs.svh" `` to the vault file
and a `workspace/designs/foo_defs.svh` symlink to another vault file, with the build file list.
On `main` the include fails, and the error is published on the vault URI, so the user does not
see it on the workspace file either:

```
file:///.../vault/abcd12345_7731: 'foo_defs.svh': No such file or directory
```

slang records each buffer's directory as the parent of the canonical path
(`SourceManager::cacheBuffer`), and `readHeader` resolves local includes against that
directory, which is the vault. So #372 is a functional failure, not only a cosmetic one.

## Root cause

- slang's `SourceManager::openCached` and `isCached` (`external/slang/source/text/SourceManager.cpp`)
  run every path through `fs::weakly_canonical`, which resolves symlinks. The canonical path
  is both the buffer's cache key and its full path.
- slang-server builds every location from `SourceManager::getFullPath` (41 call sites,
  including `Converters.cpp`, `DefinitionInfo.cpp` and `ServerDriver.cpp`), so every reported
  location carries the vault path.
- slang-server also canonicalizes on its own side, mainly in `Indexer.cpp` and
  `ServerDriver.cpp`, for document identity and include resolution.

- `-F <file list>` goes through `svGlob`, which canonicalizes (`Glob.cpp`), and the driver
  changes directory to the list's canonical parent (`Driver.cpp`), so relative entries in a
  symlinked file list resolve inside the vault.

A fix needs two separate notions: an identity (canonical path) that still deduplicates
buffers and documents, and a display path (absolute and normalized, but with symlinks kept)
that locations report. The slang side belongs in the maintainer's fork
(`AndrewNolte/slang`), which `external/slang` tracks.

## Related

- PR #373 (closed): an earlier slang-side attempt; it did not fix the reporter's setup.
- PR #613 (open, #598): unifies document identity for symlinked documents for diagnostics.
  Built at de8a5ac, it does not change this result: both configurations still return the
  vault path. It maps documents the editor opened through a symlink; #372 is about the path
  reported for a target the user never opened. A fix for #372 should build on its identity
  model rather than compete with it.
