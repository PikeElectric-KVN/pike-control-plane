# Builder evals

Does the AI App Builder still build good apps?

Nothing else in `qa/` can answer that. The backend tier proves each tool writes
what it says it writes; it never calls a model, so it cannot tell you whether
the *agent* still chooses the right tools, in the right order, with the right
arguments. And the agent's behaviour lives almost entirely in a ~700-line
system prompt that gets edited most weeks. The prompt is the product, and until
now an edit to it shipped on vibes.

This tier runs the real App Builder agent against a throwaway app and scores
what it produced.

## Why it is opt-in

It costs real API money and needs `ANTHROPIC_API_KEY`. So it is deliberately
**not** in `qa/run.sh all` and **not** in `testpaths` — a developer running the
default suite must never be billed by accident. Run it on purpose:

```bash
ANTHROPIC_API_KEY=sk-... bash qa/run.sh evals          # whole tier
ANTHROPIC_API_KEY=sk-... uv run --project backend python -m pytest \
  qa/automation/evals -q -s -k crm                     # one brief
```

`-s` is worth having: each test prints its tool-call count, blocker/warning
counts and the finding `kind`s, which is the whole diagnosis on a failure and
the drift signal on a pass.

Note the interpreter: this is the only pytest phase that runs in the backend's
own uv environment rather than `$QA_PYTHON_BIN`, because `deepeval` is a backend
dev dependency and lives in `backend/.venv` — the one place `resolve_qa_python`
deliberately refuses to look.

Like `qa/automation/backend`, a run drops `schema public` on `DATABASE_URL`.
Point it at a disposable database (`pike_test`).

With no key the tier skips rather than fails, so CI stays green without one —
and it skips at the *mark*, so the database-dropping session fixture never
fires. A keyless run costs nothing and destroys nothing.

A single turn stops at the agent loop's iteration cap, and a whole app from one
sentence routinely needs more than one. So each brief sends "continue" while the
turn comes back `paused`, up to `MAX_CONTINUATIONS` — the same thing a human
does by clicking send again, with a ceiling so a looping model costs a bounded
amount of money.

## How a brief is scored

Two scorers, because they catch different things and neither alone is enough.

**Structural — `ai_builder.audit_app`.** The same server-side check the agent
is told to satisfy before it declares a build done, so it grades the run on
exactly the contract the prompt sets. Entirely mechanical: it reads rows and
compares ids. `blockers` must be 0, `warnings` must be within the brief's
budget, and every finding `kind` is recorded so a regression names itself
("`chart_binding_broken` is back") instead of just dropping a score.

**Judgement — one deepeval `GEval` over the resulting page JSON.** For what no
mechanical check can see: band composition, whether paired widgets actually
pair, whether the KPI tiles have anything to drill into, whether the page opens
with something worth looking at. This is the part `audit_app` deliberately does
not attempt, because "is this page well composed" is precisely what the builder
already believes it got right.

A brief passes only if both do.

## Adding a brief

Drop a YAML file in `briefs/`. Each is one app, built from one prompt, with an
optional `follow_up` turn — `chart-rename.yaml` uses that to rename a column a
chart groups by, which is the one failure the builder cannot see without
calling `audit_app` again.

```yaml
name: crm
prompt: |
  Build me a CRM for a small sales team...
max_warnings: 6        # a budget, not a target; see the note in conftest.py
expect_tables: [Contacts, Companies, Deals]
```

Keep briefs short and in a user's words. A brief that spells out which tools to
call is testing your prompt-writing, not the builder.
