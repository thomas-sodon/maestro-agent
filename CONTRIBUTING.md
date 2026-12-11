# Contributing to Maestro

Thanks for taking a look. Maestro is a research project maintained by one person, so small, focused pull requests with tests are the easiest to review and land.

## How contributions reach the code

This public repository is released as squashed snapshots of the maintainer's development repository, which is also where the loop opens its own pull requests. Contributions work like this:

1. Open an issue or a pull request here as usual.
2. Once a pull request is reviewed and approved, the maintainer ports it into the development repository. You keep authorship there through a `Co-authored-by` trailer.
3. The change appears here with the next snapshot, and your pull request is closed with a link to it.

Issue and PR numbers written as `#NNNN` in code, docs and proposals refer to the development repository, so they do not resolve here.

## Set up

You need Python 3.14 or later.

```bash
git clone https://github.com/thomas-sodon/maestro-agent.git && cd maestro-agent
pip install -e "maestro_sdk/"            # sibling SDK; mypy and the test suite import it
pip install -e ".[dev,email]"            # the email extra keeps the full suite resolvable
pip install -e ".[browser]" && playwright install chromium   # only for browser tests
```

## Quality gates

CI runs these on every pull request, and all of them must pass:

```bash
python3.14 -m ruff check maestro/ tests/ scripts/ && python3.14 -m mypy maestro/ scripts/ && python3.14 -m pytest tests/ -v
python3.14 -m pytest tests/browser/ -v -m browser --no-cov --browser chromium
(cd maestro_sdk && python3.14 -m ruff check src/ tests/ && python3.14 -m mypy src/ && python3.14 -m pytest tests/ -v)
```

- **Coverage is 100%.** New code needs tests that reach every line, including fallback and guard branches, not only the happy path.
- **Unit tests stay hermetic.** No real subprocesses, network calls, `sleep` or long-lived connections. All file I/O goes through the `mem_fs` fixture. Each unit test must finish in 5 seconds; see [docs/testing.md](docs/testing.md).
- **Bugs get a failing test first.** Show the bug in a test, then fix it.
- **Structural guards are part of the suite.** Tests such as `tests/test_structural_guards.py` and `tests/test_retired_concepts.py` enforce single owners and banned patterns. If one fails, read its message before working around it: it usually names the module that owns what you are changing.
- **`tests/live/` spends real money.** It drives a real model and is deselected by default. It runs only with `MAESTRO_LIVE_LLM=1` and a real credential, and it never runs in CI. You don't need to run it.

`maestro gate-check --full` runs ruff, mypy and pytest plus the `maestro_sdk` gates locally and prints a per-gate summary. The browser tests are separate.

## Before you change something

- Read [CLAUDE.md](CLAUDE.md). It is written for coding agents, but its invariants are load-bearing for people too: human approval for every self-change, the action gate on Bash, the single owners of merge truth, CI truth and gap labels, and the taint fence for external text.
- For larger changes, open an issue first. The design history lives in [docs/proposals/](docs/proposals/README.md); a new mechanism usually starts as a proposal there.
- Keep `docs/` and code in step. Update CLAUDE.md only when an invariant changes.

## Things that belong to the maintainer

- **"Thomas" is the operator.** Prompts, docs and messages address the human operator by name, and `maestro.production.toml` is the maintainer's own deployment. Use your own overlay (for example `maestro.local.toml`) when you run the loop; see [docs/run-on-your-repo.md](docs/run-on-your-repo.md).
- **`gap:*` labels.** Only the maintainer's login can turn an issue into work for the loop. Please don't apply `gap:*` labels yourself.

## Pull requests

- Use a branch per change, and explain *why* in the description, not only what changed.
- Fill in the pull request template's checklist.
- Pull requests from first-time contributors wait for the maintainer to approve the CI run before it starts.

## Security

Please report vulnerabilities privately as described in [SECURITY.md](SECURITY.md), not in a public issue.

## Conduct

This project follows the [code of conduct](CODE_OF_CONDUCT.md).
