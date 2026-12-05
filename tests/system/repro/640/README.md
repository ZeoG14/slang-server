# #640: inlay hints and hover fail on a parameterized class inside a module

Issue: https://github.com/hudson-trading/slang-server/issues/640

## Preconditions

A full design must be active (`slang.setTopLevel` or a build file). Without one,
`ShallowCompilation::getDesignSymbol` returns early and the failure does not occur.

## Steps

1. Workspace containing `m.sv`:

   ```systemverilog
   module m #(parameter N = 1);
     class c #(N);
     endclass
   endmodule
   ```

2. Set `m.sv` as the top level and open it.
3. Request `textDocument/inlayHint` for the whole file, or `textDocument/hover` on `N`
   in `class c #(N)`.

## Observed (before the fix, `main` at 26e94cd)

Both requests fail with JSON-RPC error `-32603`:

```
source:1:6: error: expected expression
m.c#(<unset>)::N
     ^
source:1:13: error: expected expression
m.c#(<unset>)::N
            ^
source:1:14: error: invalid access token; '::' should be '.'
m.c#(<unset>)::N
             ^
```

Reproduced by `ActiveDesignRequestsTolerateParameterizedClassMembers` in
`tests/cpp/ActiveInstanceTests.cpp` (clang-21 release build, Linux container from
`scripts/ci/container.sh`): 2 of 2 assertions failed with the message above.

## Root cause

`ActiveDesignContext::getDesignSymbol` maps a shallow symbol to the full design by
re-parsing `Symbol::getHierarchicalPath()` with `Compilation::parseName`. For a member of
a parameterized class the path is `m.c#(<unset>)::N`, which is not valid name syntax, and
`parseName` throws instead of reporting "not found".

## Fix

`lookupHierarchicalPath` (`src/ast/ServerCompilationAnalysis.cpp`) parses the path with
`Compilation::tryParseName` and returns an empty `LookupResult` when it does not parse, so
the request falls back to the shallow symbol. It replaces the same throwing
`parseName` + `Lookup::name` block at all six places it was duplicated: `lookupDesignSymbol`,
`lookupHierSymbol`, `lookupScopeChain`, `isWcpVariable`, `getHierDocParams` and
`lookupConeSymbol`. `lookupConeSymbol` still reports "Could not find path in compiled
design" when nothing is found.

## After the fix

| Check | Result |
|---|---|
| `ActiveDesignRequestsTolerateParameterizedClassMembers` (spot test) | passes |
| `test_repro.py::test_640_parameterized_class_in_active_design` (real binary) | passes |
| `server_unittests`, clang-21 release | 586/586 |
| `server_unittests`, clang-21 ASan + UBSan + LSan | 586/586 |
| `pytest tests/system` | 7 passed, 1 expected failure (macro-chain stack) |

## Follow-ups

`Scope::lookupName` also calls `parseName`, so `ActiveDesignContext.cpp` (package member
lookup) and `SlangServer.cpp` (`pkg->lookupName`) can still throw on unparseable text, for
example a parameterized class inside a package.
