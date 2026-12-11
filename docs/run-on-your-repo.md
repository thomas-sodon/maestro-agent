# Running Maestro on your own repository

Maestro has so far run in production only on its own codebase, with the default `self_evolution` focus. Pointing it at another repository uses config that exists and is tested, but has not been exercised in production. Treat a first run as an experiment, and watch its first plans and pull requests closely.

## What you need

- **A Python repository.** The quality gates Maestro runs on its own changes are ruff, mypy and pytest (`maestro/gate_check.py`, `maestro/evolution_quality.py`). A repository those three cannot check will fail every gate.
- **A separate GitHub account for the bot.** Maestro pushes branches, opens pull requests and comments as whoever owns `GITHUB_TOKEN`. Startup refuses a config whose operator list includes that same login (`_refuse_own_operator_login` in `maestro/cli.py`), because the loop could then label its own work as yours. Give the bot account write access to the repository, and keep merge rights with people.
- **An operator login: yours.** Only an issue labelled `gap:maestro` by a login in `[evolution_fuel] operator_github_logins` becomes work (`classify_gap_trust` in `maestro/evolution_fuel.py`). Nothing else feeds the loop autonomously: messages you send it from the dashboard or Telegram, and the PRs it already has open, are the only other inputs.
- **A Claude credential** (`ANTHROPIC_API_KEY` is recommended for unattended use) and the secrets listed in [deployment.md](deployment.md#environment-variables-secrets-only).

## Configure it

Put your settings in your own overlay, for example a gitignored `maestro.local.toml`, and select it with `MAESTRO_ENV=local`. Don't edit `maestro.production.toml`: that is the maintainer's deployment.

```toml
[github]
repo = "you/your-repo"          # where PRs and gap issues live
reviewer = "you"                # who is asked to review each PR

[work]
repo_workspace = "/path/to/your-repo"   # the checkout Maestro edits (empty = this checkout)
github_repo = "you/your-repo"           # PR target (empty = [github] repo)
gate_source_path = "src/"               # what ruff and mypy check
gate_tests_path = "tests/"              # what pytest runs
gate_lint_extra_paths = []              # set this whenever you retarget source and tests
focus_profile = "self_evolution"        # see below

[evolution_fuel]
operator_github_logins = ["you"]        # never the bot's login

[dashboard]
host = "0.0.0.0"                        # only inside a container; see deployment.md
```

`focus_profile = "external_delivery"` turns off the introspective phases (`evolve`, `audit_self_model`, `curate_pending_plans`). Note that `evolve` is the phase that turns gap issues into plans. Under `external_delivery` the loop therefore only works on what you send it directly, and on the PRs it already has open. That profile has never run in production.

Not every code path is redirected by `[work]` yet. `tests/test_work_target_chokepoint.py` lists the sites that are still bound to `[paths] workspace`.

## Prepare the repository

1. Create the label: `gh label create gap:maestro --repo you/your-repo`. Maestro reads the label but never creates it.
2. File an issue that describes one concrete gap, and apply the `gap:maestro` label from your own account.
3. Make sure `main` is green. A red `main` makes every plan inherit a failing gate, and the self-health check will open a gap issue about it.

## Run it with Docker

`docker-compose.yml` mounts only this checkout, at `/workspace`. To work on another repository, mount its checkout too, and set `repo_workspace` to the path inside the container:

```yaml
# docker-compose.override.yml
services:
  loop:
    volumes:
      - /path/to/your-repo:/target
```

Then set `repo_workspace = "/target"` in your overlay.

Some host-specific defaults may need changing:

- **Git identity.** Commits made inside the container need an author. Set `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME` and `GIT_COMMITTER_EMAIL` in `.env` (they are commented out in `.env.example`), or the first commit fails.
- **User and group IDs.** The image creates its `maestro` user with UID/GID 1002 to match the maintainer's host. If your bind-mounted checkouts belong to another UID, change both values in the `Dockerfile`; see [deployment.md](deployment.md#bind-mount-permissions).
- **Resources.** Compose reserves up to 4 CPUs and 6 GB of memory for the loop. Lower them in an override file if your host is smaller.

## What happens next

On each pass of `evolve`, Maestro reads the trusted gap issues and drafts a plan for one of them. It checks the plan's references against the tree and submits it as `pending_review`. You approve, reject or request changes on the dashboard (`maestro serve`) or in Telegram. An approved plan is implemented on a `maestro/evolve/*` branch, self-reviewed, gated, and opened as a pull request. From then on, `tend_evolution_prs` keeps that PR mergeable until you merge or close it. See [self-evolution.md](self-evolution.md) for the details, and [cli.md](cli.md) for the read-only reports (`pr-owed-act`, `cost-report` and others) that show what the loop is doing.
