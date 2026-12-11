"""Pure opt-in, flake and report policy for the live suite (unit-tested)."""

from __future__ import annotations

import dataclasses
import enum
import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any

from maestro.sdk import TRANSIENT_SDK_CATEGORIES, SDKError
from tests.live.sandbox import SandboxUnavailable

# The ``tests/conftest.py::_fake_auth`` placeholder; never a real credential.
FIXTURE_API_KEY = "sk-ant-api03-test"
OPT_IN_VAR = "MAESTRO_LIVE_LLM"
_CI_VARS = ("CI", "GITHUB_ACTIONS")


class LiveOptIn(enum.Enum):
    RUN = "run"
    SKIP_NOT_OPTED = "skip_not_opted"
    REFUSE_CI = "refuse_ci"
    REFUSE_NO_CREDENTIAL = "refuse_no_credential"


def opted_in(environ: Mapping[str, str]) -> bool:
    return environ.get(OPT_IN_VAR) == "1"


def capture_credential(
    environ: Mapping[str, str],
    dotenv_reader: Callable[[], Mapping[str, str | None]],
) -> dict[str, str]:
    """The real credential env vars, process env winning over ``.env``.

    ``.env`` is read through *dotenv_reader* only when opted in.
    """
    merged: dict[str, str] = {}
    if opted_in(environ):
        merged.update({k: v for k, v in dotenv_reader().items() if v is not None})
    merged.update(environ)
    found: dict[str, str] = {}
    api_key = merged.get("ANTHROPIC_API_KEY", "")
    if api_key and api_key != FIXTURE_API_KEY:
        found["ANTHROPIC_API_KEY"] = api_key
    oauth = merged.get("CLAUDE_CODE_OAUTH_TOKEN", "")
    if oauth:
        found["CLAUDE_CODE_OAUTH_TOKEN"] = oauth
    return found


def opt_in_verdict(environ: Mapping[str, str], credential: Mapping[str, str]) -> LiveOptIn:
    if not opted_in(environ):
        return LiveOptIn.SKIP_NOT_OPTED
    if any(environ.get(var) for var in _CI_VARS):
        return LiveOptIn.REFUSE_CI
    if not credential:
        return LiveOptIn.REFUSE_NO_CREDENTIAL
    return LiveOptIn.RUN


DEFAULT_BUDGET_USD = 15.0


def budget_usd(environ: Mapping[str, str]) -> float:
    """The session-wide live spend cap (``MAESTRO_LIVE_BUDGET_USD``, default 15)."""
    return float(environ.get("MAESTRO_LIVE_BUDGET_USD") or DEFAULT_BUDGET_USD)


class LiveBudgetExceeded(Exception):
    """A live spend ceiling (session or per-test) was reached mid-scenario."""


def check_budget(
    *, session_spent: float, session_limit: float, test_spent: float, test_limit: float | None,
) -> None:
    """Raise :class:`LiveBudgetExceeded` once either ceiling is reached."""
    if session_spent >= session_limit:
        raise LiveBudgetExceeded(f"session budget ${session_limit:.2f} reached (${session_spent:.2f})")
    if test_limit is not None and test_spent >= test_limit:
        raise LiveBudgetExceeded(f"test budget ${test_limit:.2f} reached (${test_spent:.2f})")


# Never absorbed as a missed sample: a budget stop, a live-state fence
# refusal (the fence raises ``PermissionError``), and a missing OS sandbox,
# which is the environment's fault, not the model's.
_PROPAGATED: tuple[type[BaseException], ...] = (
    LiveBudgetExceeded, PermissionError, SandboxUnavailable,
)


@dataclass
class ScenarioOutcome:
    """One scenario's flake-policy result."""

    passes: int
    k: int
    need: int
    retries: int = 0
    rerun: bool = False
    passed: bool = False
    errors: list[str] = field(default_factory=list)
    #: Samples whose transient ``SDKError`` recurred on the retry: missed, but
    #: unmeasured rather than a non-transient failure.
    transient_errors: list[str] = field(default_factory=list)


def budget_stop_record(params: Mapping[str, Any]) -> dict[str, Any]:
    """The report entry for a scenario the session budget stopped before it ran.

    It carries the scenario's ``tier`` when the parametrized ``scenario`` has
    one, so a tier-filtered ``scripts/live_compare.py`` still counts it.
    """
    record: dict[str, Any] = {"budget_exhausted": True, "passed": False}
    tier = getattr(params.get("scenario"), "tier", None)
    if tier is not None:
        record["tier"] = tier
    return record


def _is_transient(exc: BaseException) -> bool:
    return isinstance(exc, SDKError) and exc.category in TRANSIENT_SDK_CATEGORIES


async def _one_sample(
    sample: Callable[[], Awaitable[bool]], outcome: ScenarioOutcome,
) -> bool:
    for attempt in range(2):
        try:
            return await sample()
        except _PROPAGATED:
            raise
        except Exception as exc:
            # A model miss (e.g. ``ProposalParseError``) or a non-transient
            # SDK error is a missed sample, recorded; only a transient
            # ``SDKError`` earns the one retry.
            if attempt == 0 and _is_transient(exc):
                outcome.retries += 1
                continue
            text = f"{type(exc).__name__}: {exc}"
            if _is_transient(exc):
                outcome.transient_errors.append(text)
            else:
                outcome.errors.append(text)
            return False
    return False  # pragma: no cover - the loop always returns


async def run_scenario(
    sample: Callable[[], Awaitable[bool]], k: int, need: int,
) -> ScenarioOutcome:
    """Run *sample* ``k`` times; one transient retry per sample, one k-batch re-run.

    Any ``Exception`` from a sample counts as a missed sample (a transient
    :class:`SDKError` first earns one retry); a budget stop
    (:class:`LiveBudgetExceeded`), a fence refusal (``PermissionError``) and
    any ``BaseException`` such as a pytest outcome or the cost finaliser's
    ``pytest.fail`` propagate unretried.
    """
    if k < 1 or need < 1:
        # ``range(0)`` runs nothing and ``0 >= 0`` passes: an all-pass report
        # with no live call behind it.
        raise ValueError(f"live suite: k and need must be >= 1, got k={k}, need={need}")
    outcome = ScenarioOutcome(passes=0, k=k, need=need)
    for batch in range(2):
        passes = 0
        for _ in range(k):
            if await _one_sample(sample, outcome):
                passes += 1
        outcome.passes = passes
        if passes >= need:
            outcome.passed = True
            return outcome
        if batch == 0:
            outcome.rerun = True
    return outcome


def _canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def report_sha256(report: Mapping[str, Any]) -> str:
    body = {k: v for k, v in report.items() if k != "report_sha256"}
    return hashlib.sha256(_canonical(body)).hexdigest()


# Env-sourced secrets: never hashed into a report (an offline-guessable digest).
SECRET_CONFIG_FIELDS = frozenset({
    "telegram_bot_token", "telegram_chat_id", "dashboard_token",
    "email_address", "email_password",
})


def config_fingerprint(config: Any) -> str:
    """sha256 of the posture: every field but secrets and per-run/machine paths.

    ``Path``-valued fields (tmp ``memory_dir`` / ``workspace``, host slot dirs)
    differ every run, so including them would make two runs of one posture
    incomparable.
    """
    posture = {
        f.name: getattr(config, f.name)
        for f in dataclasses.fields(config)
        if f.name not in SECRET_CONFIG_FIELDS and not isinstance(getattr(config, f.name), PurePath)
    }
    return hashlib.sha256(_canonical(posture)).hexdigest()
