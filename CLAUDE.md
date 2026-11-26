# Global Stock Market Pulse — instructions for Claude sessions

## Plan

- `docs/roadmap.md` is the only plan: lots, waves, dependencies, state,
  decisions and idea box. Read it first; update it in the same turn as any
  decision or finished lot.
- Specifications live in `docs/data_sources.md` (sources, data quality,
  steps F/G/S) and `docs/data_governance.md` (terms of use, data
  protection). They never track state.
- Parallel lots follow section 2 of the plan: one session per lot, each in
  its own git worktree, self-contained brief, tests required.

## Autonomy

- **Without asking**: merge worker branches into `main`, commit locally,
  fix a failing test or a merge conflict, choose a technical or wording
  detail, start the next unblocked lot of the plan.
- **Always ask**:
  - push, or anything that publishes (demo, MCP server reachable from
    outside, article, screenshots);
  - delete data, tables or branches the author may need;
  - create any account, API key, secret or cloud resource (Neon role,
    GitHub secret, dlt credentials);
  - call any paid service or API — including the Claude API, which this
    project does not use;
  - any network call to a source whose compliance item (G1–G8) is not
    cleared;
  - change the refresh cadence or the GitHub Actions schedules;
  - reaching checkpoint C1 or C2 of the plan (how the agent and the
    evaluation run): stop, present `docs/study_agent_runtime.md` with a
    recommendation, and wait for the author's choice;
  - any choice that changes what the author sees in the dashboards or in
    the agent's answers, including the advice boundary and evaluation
    thresholds.
- Approval for one irreversible action never extends to the next.
- Decisions come in one batch per wave, each with a recommended default
  that applies without an answer — except anything irreversible.

## Data protection

- Never commit secrets, raw third-party files (`data/`) or personal data
  (`private/`); the `detect-secrets` and `no-raw-data` hooks run on every
  commit. Run `pre-commit run --all-files` before proposing a commit.
- The repository is public: never print raw rows, connection strings or
  values derived from secrets in CI logs.

## Language

- Everything in the repository is in English: code, comments, commits,
  docs.
- The agent answers in the language of the question.
- Conversation with the author: French.
