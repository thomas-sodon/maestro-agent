# Maestro

[![Quality Gates](https://github.com/thomas-sodon/maestro-agent/actions/workflows/quality-gates.yml/badge.svg)](https://github.com/thomas-sodon/maestro-agent/actions/workflows/quality-gates.yml)

> **Status: active research project.** Maestro is a human-gated agent that resolves issues a human files. So far it has been proven only on its own codebase. Issue and PR numbers (`#NNNN`) cited in code, docs and proposals refer to the private development repository, whose history is squashed for each public release, so they do not resolve here.

> **For clients: what this demonstrates**
> - An agent loop on the Claude Agent SDK that turns operator-filed GitHub issues into reviewed pull requests, where every plan waits for human approval and every Bash call during task runs and plan implementation passes a `PreToolUse` action gate.
> - CI quality gates enforcing 100% test coverage, plus structural AST guards.
> - Reusable parts extracted into standalone repos: [answerable-ai-review](https://github.com/thomas-sodon/answerable-ai-review) (AI PR review) and [claude-code-pipeline](https://github.com/thomas-sodon/claude-code-pipeline) (plan → PR workflows).

## What Maestro is

Maestro is an engineering agent built on the Claude Agent SDK. An operator files a GitHub issue and labels it `gap:maestro`. Maestro plans a change that closes the gap and grounds the plan in the tree it will touch. It then submits the plan for human approval on a dashboard or in Telegram. Once a human approves the plan, Maestro implements it on its own branch. It reviews its own diff, runs ruff, mypy and pytest until they pass, opens a pull request, and keeps that pull request mergeable until a human merges or closes it. Maestro never merges its own work.

Only a label applied by a login listed in `[evolution_fuel] operator_github_logins` counts, so the loop cannot hand itself work. A self-health check may also open a gap of its own, for example when `main` has stayed red past a grace period.

For the design, start with [docs/loop-lifecycle.md](docs/loop-lifecycle.md) and [docs/self-evolution.md](docs/self-evolution.md). [CLAUDE.md](CLAUDE.md) is the dense, agent-facing list of invariants, and [docs/modules.md](docs/modules.md) is the module reference. Docs and prompts call the human operator "Thomas": the repository owner, [@thomas-sodon](https://github.com/thomas-sodon). The coined vocabulary (owed-act, stand-down and the rest) is defined in [docs/lexicon.md](docs/lexicon.md).

## How it works

Each loop iteration runs the phases of `_LOOP_PHASES` (`maestro/loop/iteration.py`) in order. It persists its position after each phase, so a restart resumes where it stopped. Several phases are cadence- or flag-gated and skip most iterations.

```mermaid
flowchart TD
    ensure["ensure_main_branch"] --> contrib["check_contributions"] --> msgs["process_messages"]
    msgs --> tend["tend_evolution_prs"] --> respond["respond_to_messages"]
    respond --> implement["implement_approved_plans"] --> merged["check_merged_plans"]
    merged --> rejected["process_rejected_plans"] --> run["run_task"] --> evolve["evolve"]
    evolve --> audit["audit_self_model"] --> curate["curate_pending_plans"] --> dream["dream"]
    dream -->|next iteration| ensure

    gap(["Operator files a gap:maestro issue"]) --> evolve
    evolve -->|plan: pending_review| human{{"Human approval<br/>(dashboard or Telegram)"}}
    human -->|approved| implement
    human -->|rejected| rejected
    implement -->|PR opened| tend
    tend -->|human merges| merged

    gate[["tool_gating PreToolUse action gate:<br/>no PR merge/ready/open bypass,<br/>no foreign push or outward act"]]
    run -. every Bash call .-> gate
    implement -. every Bash call .-> gate
```

## Track record

The figures below are as of 2026-12-11. They come from the live plan ledger (`evolution_plans.jsonl`, which covers plans created from August 2026) and from the private repository's pull requests.

| Measure | Value |
|---|---|
| All plans in the ledger | 63 merged, 192 rejected, 677 obsolete, 11 failed |
| Self-directed era (to November) | 35 merged against 190 rejected and 655 obsolete |
| Gap-driven era (from December) | 28 loop PRs merged between Dec 4 and Dec 9 and none closed unmerged; 2 plans rejected since Dec 1 |
| Where the December work came from | All 27 gap issues were filed by the operator; the loop opened none |
| What it changed | Only Maestro itself; at least 11 of the 28 merges remove dead code, and the rest are small fixes |
| Share of merged PRs since Dec 1 | 28 from the loop, 46 from human-steered Claude Code sessions |
| Spend | About $5,000 since August, falling from $2,244 in September to $207 in December; about $7 per merged PR in December |

That is promising, not proven: six days of work on one repository, all of it filed by the person who also reviews it.

## What we learned

- **Without an external objective, self-directed evolution collapses into self-reference.** In its self-directed era the planner kept proposing changes to its own machinery. Most rejections and prunes were "already done", "duplicate" or "false premise", and the human reviewer ended up as the grounding oracle.
- **Grounding the work in human-filed issues changed the acceptance rate more than any planner change did.** Once every plan had to close an issue a human filed, and its premises were checked against the tree before review, almost every plan that reached review was accepted. Whether that holds on a codebase other than Maestro's own is the open question.
- **Human-steered workflows still do most of the work.** The plan → impl → review → PR pipeline in [`.claude/workflows/`](.claude/workflows/) (extracted as [claude-code-pipeline](https://github.com/thomas-sodon/claude-code-pipeline)), run by a person on demand, merged more pull requests than the loop did over the same weeks. The loop earns its place only if it keeps closing filed issues without a person driving each one.
- **The revenue thesis was dropped.** An earlier charter had Maestro pay for itself by running revenue streams. That lineage was retired before any stream earned, along with the consciousness, self-model reflection and task-generation experiments.

## Architecture highlights

- **Action-gated Bash** — `maestro/tool_gating.py` installs a `PreToolUse` gate that refuses PR merge/ready/open bypasses, foreign pushes and outward acts, in-process and across `cli_paced` subprocesses.
- **Chokepoints** — merge truth (`is_pr_settled`), CI truth (`ci_diagnosis`) and the owed act (`pr_owed_act.classify_pr_owed_act`) each have one owner, so no scope re-derives them privately.
- **Gap fuel with a trust check** — `maestro/evolution_fuel.py` is the one owner of `gap:*` labels; a label counts only when an operator login applied it or the loop's own detector opened the issue.
- **Structural AST guards** — `tests/structural_guards.py` and the tests around it enforce sole owners, retired concepts and banned patterns at CI time.
- **Taint fencing** — `maestro/taint.py` is the only way external text enters a prompt, as a fenced `UntrustedText`.

## Getting Started

### Prerequisites

- Python 3.14+
- A Claude API key (recommended) **or** an OAuth token from a Claude Max/Pro subscription
- A GitHub token (`GITHUB_TOKEN`); the startup secret check requires one

To point Maestro at a repository of your own, read [docs/run-on-your-repo.md](docs/run-on-your-repo.md) first: it needs a separate bot account, an operator login and its own config overlay. The quality gates it runs are Python-only (ruff, mypy, pytest).

### Installation

```bash
git clone https://github.com/thomas-sodon/maestro-agent.git && cd maestro-agent
pip install -e "maestro_sdk/"   # sibling SDK the cli_paced provider imports; mypy and the test suite need it
# Base install. Add the email extra — ".[dev,email]" — to use MAESTRO_EMAIL_* or run the full test suite.
pip install -e ".[dev]"
```

### Authentication

Maestro needs one of two credential types. Set the chosen variable in your `.env` file or shell environment.

**Option 1 — API key (pay-per-token)**

1. Create an account at [console.anthropic.com](https://console.anthropic.com)
2. Generate an API key
3. Add to `.env`:
   ```
   ANTHROPIC_API_KEY=sk-ant-api03-...
   ```

**Option 2 — OAuth token (Max/Pro subscription, personal use)**

1. Install the Claude CLI:
   ```bash
   npm install -g @anthropic-ai/claude-code
   ```
2. Generate a long-lived token (~1 year):
   ```bash
   claude setup-token
   ```
   This opens a browser for authentication and prints a long-lived token.
3. Copy the token and add to `.env`:
   ```
   CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-...
   ```
4. When the token expires, re-run `claude setup-token` to generate a new one.

> If both are set, Maestro's auth check reports `CLAUDE_CODE_OAUTH_TOKEN`, but the Claude CLI bills `ANTHROPIC_API_KEY` first, so cost samples are stamped `metered` and a WARNING is logged. Set only one.

### Configuration

Maestro uses TOML files for configuration and environment variables for secrets only.

**Secrets** (set in `.env` or your shell):

| Variable | Required | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | One of these | Claude API key (pay-per-token) |
| `CLAUDE_CODE_OAUTH_TOKEN` | is required | OAuth token from Max/Pro subscription |
| `GITHUB_TOKEN` | Yes | GitHub PAT (`contents:write`, `pull_requests:write`, `issues:write`) |
| `TELEGRAM_BOT_TOKEN` | No | Telegram bot token for notifications |
| `TELEGRAM_CHAT_ID` | No | Telegram chat ID for notifications |
| `MAESTRO_DASHBOARD_TOKEN` | Set it before binding to a non-loopback host | Bearer token for dashboard auth (`openssl rand -base64 32`) |
| `MAESTRO_ENV` | No | Environment name — loads `maestro.{env}.toml` overlay (`docker compose` defaults to the neutral `docker`; `production` is the maintainer's own deployment) |

**TOML configuration** (in `maestro.toml` with per-environment overrides):

| Section | Key | Default | Purpose |
|---|---|---|---|
| `[paths]` | `workspace` | `"."` | Git repo root (~ expanded, relative to cwd) |
| `[paths]` | `memory_dir` | `"data"` | Persistent state directory (relative to cwd / repo root) |
| `[github]` | `repo` | `""` | GitHub repo for evolution PRs (e.g. `owner/repo`) |
| `[dashboard]` | `port` | `8420` | Dashboard port |
| `[dashboard]` | `host` | `"127.0.0.1"` | Dashboard bind address (the production overlay binds `"0.0.0.0"` inside the container) |
| `[cli]` | `verbose` | `false` | Enable debug logging |

See `maestro.toml` for all settings (timeouts, loop intervals, limits). Per-environment overrides are in `maestro.{env}.toml` files, selected by `MAESTRO_ENV`. 

### Try it: `maestro loop --smoke`

`maestro loop --smoke --max-iters 1` runs one fast iteration of the loop (without `--max-iters` the loop is unbounded): one tool-free `smoke_probe` call exercises the production SDK settings, and every phase that spends tokens, does external work or downstream evolution is skipped. See [docs/cli.md](docs/cli.md) for every other subcommand.

## Packages

- [`maestro_sdk/`](maestro_sdk/README.md) — drives the interactive Claude Code TUI through a pty at a paced keystroke cadence.

## Web Dashboard

Start it with `maestro serve`, then open `http://localhost:8420`.

From the dashboard you can:

- Review plans — **approve**, **reject** or **request changes** on proposed code changes
- See the loop's open questions about gap issues, and exchange messages with it
- Browse journal entries
- Monitor task history and metrics
- View live logs with App/SDK source filtering and per-level filtering
- Browse SDK session logs — see the full Claude interaction for each query

## Docker Deployment

Maestro runs in Docker with two services: `loop` (autonomous agent) and `dashboard` (web UI on port 8420). Credentials are read from a `.env` file. `docker compose` loads the neutral `maestro.docker.toml` overlay unless `MAESTRO_ENV` says otherwise; it names no repository, so set your own target first ([docs/run-on-your-repo.md](docs/run-on-your-repo.md)).

```bash
docker compose build
docker compose up -d              # Start loop + dashboard
docker compose logs -f loop       # Follow loop output
docker compose stop               # Graceful shutdown
```

**Note:** The `maestro shutdown` and `maestro kill` CLI commands use PID files and only work within the same process namespace. In Docker, use `docker compose stop` for graceful shutdown and `docker compose down` to remove containers.

For full deployment details (volumes, backup, restore), see [docs/deployment.md](docs/deployment.md).

## Development

```bash
# Install in dev mode (the email extra keeps the full test suite resolvable)
pip install -e "maestro_sdk/" && pip install -e ".[dev,email]"

# Run all quality gates
ruff check maestro/ tests/ && mypy maestro/ && pytest tests/ -v

# Browser tests (dashboard UI in headless Chromium)
pip install -e ".[dev,browser]" && playwright install chromium
pytest tests/browser/ -v -m browser --no-cov --browser chromium
```

All code must pass lint (ruff), type checking (mypy), tests (pytest), and maintain 100% coverage before merging. Component tests (`tests/component/`, marked `component`) run inside the main `pytest tests/` run; browser tests run separately in CI.

### AI Code Review

The maintainer's development repository reviews pull requests with [Answerable](https://github.com/thomas-sodon/answerable-ai-review), an external AI reviewer pinned to a commit SHA. It posts inline findings, and the loop reads its comment contract to know what a PR still owes ([docs/review-process.md](docs/review-process.md)). It needs a Claude credential as a repository secret, which pull requests from forks never receive, so this public repository's CI runs the quality gates only.

Run it by hand against a PR:

```bash
pip install -e ".[dev]"   # installs the pinned answerable CLI
answerable --repo owner/repo --pr 42 --dry-run
```

## Contributing

Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) and the [code of conduct](CODE_OF_CONDUCT.md). Report security issues privately as described in [SECURITY.md](SECURITY.md), not in a public issue.

## Support & hire

If this project saves you time, you can support its maintenance:

- **[Support my open-source AI tools](https://buy.stripe.com/6oUaEQ2Rq0dScUyerDebu00)**: pay what you want, from $1.

Want help putting AI review and agents to work on your own code?

- **[AI pull request review, set up on your repo, from $40](https://www.upwork.com/services/product/development-it-ai-code-review-on-your-github-pull-requests-with-claude-set-up-and-tested-2131489827983511439)**: I add
  [answerable-ai-review](https://github.com/thomas-sodon/answerable-ai-review) to your GitHub repository and test it on a real pull request.
- **[30-minute Claude agent consult, $49](https://thomassodon.com/#services)**: Claude Agent SDK, Claude Code
  workflows, or agent design.

Services are paid through Upwork. The support link above goes through Stripe.

## License

MIT — see [LICENSE](LICENSE).
