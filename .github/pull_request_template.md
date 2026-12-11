## Why

<!-- The problem this solves. Link the issue if there is one. -->

## What changed

## Checklist

- [ ] `ruff`, `mypy` and `pytest` pass locally, with coverage at 100%
- [ ] New behaviour has tests, including the fallback and guard branches; a bug fix starts with a failing test
- [ ] Tests are hermetic: `mem_fs` for file I/O, no real subprocess, network or `sleep`
- [ ] Docs updated where behaviour changed; CLAUDE.md only if an invariant changed
