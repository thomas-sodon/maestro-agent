# Security policy

Maestro runs an LLM agent with GitHub write credentials and a shell. Its safety
rests on a few gates: every self-change waits for human approval, `Bash` is
action-gated against pushes, merges and other outward acts
(`maestro/tool_gating.py`), registered external text enters prompts only inside
a taint fence (`maestro/taint.py`), and the dashboard requires a bearer token
once it binds beyond loopback. A way around any of them is a vulnerability.

## Reporting a vulnerability

Please report it privately through GitHub: open the repository's **Security**
tab and choose **Report a vulnerability**. Do not open a public issue or pull
request for it.

Include what you ran, what the agent or dashboard did, and what you expected
the gate to do. A minimal reproduction (a prompt, a command string the action
gate admitted, or an HTTP request) helps most.

This is a personal research project maintained by one person, so there is no
bounty and no response-time guarantee. Reports are read, and fixes for a
confirmed gate bypass take priority over other work.

## In scope

- Bypasses of the action gate: a `Bash` call, or any tool the gate should deny, that pushes, merges, opens
  or readies a PR, writes a release, secret or tag, or reaches a remote other
  than the task's own, without human approval.
- Plan approval bypasses: a plan that is implemented or merged without a
  matching dashboard or Telegram approval, or an approval that lands on content
  the reviewer did not see.
- Prompt-injection paths where external text reaches a prompt outside the
  taint fence.
- Dashboard authentication, CSRF or rate-limit bypasses, and anything that
  leaks a token or secret into logs, the journal or a PR body.

## Out of scope

- Findings that need an attacker to already control the host, the `.env`
  file, or the operator's GitHub or Telegram account.
- The operator approving a harmful plan: approval is the trust boundary.
- Spending: the loop spends model credits by design; the burn-rate throttle
  limits the rate, not the total.
