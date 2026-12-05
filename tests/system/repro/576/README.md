# #576: recursive include crash

Issue: https://github.com/hudson-trading/slang-server/issues/576 (fixed in #580).

`workspace/` is the reporter's reproducer from
https://github.com/Ozzy1423/slang-reproducers/tree/main/recursive-include: two packages that
refer to each other, each pulled in by a source file through `` `include ``.

Opening every `.sv` file crashed v0.3.1 (`SIGBUS` on macOS, per the issue thread).
`test_repro.py::test_576_mutually_dependent_includes` keeps it fixed.
