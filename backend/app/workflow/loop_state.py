"""Where a run is inside its loops, carried across a pause.

A step can pause a run mid-loop: a Python / Tool step offloaded to a runtime,
or an approval. The run resumes later from that step's snapshot. The snapshot
held only the context, not the loop's position, so the resume finished the rest
of THAT iteration's body and ended the run — every remaining item dropped, the
run still reported "success". A 284-invoice loop processed one invoice per run.

While a loop body runs, the context carries a stack of frames under
`LOOP_STACK_KEY` (internal: `_`-prefixed keys are kept out of user-visible
context and debug output). A pausing step's snapshot copies it under
`SNAPSHOT_KEY`; the resume reads it back and carries on with the next items,
then the steps after the loop — nested loops included.
"""
from __future__ import annotations

from typing import Any

# In the live run context. One frame per enclosing loop, innermost last:
# {loop_step_id, items, index, item_var, body_step_id, after_step_id}
LOOP_STACK_KEY = "_loop_stack"

# In a pause snapshot (tool_test_jobs / workflow_approvals .context_snapshot).
SNAPSHOT_KEY = "__pike_loop_stack"


def snapshot_context(context: dict) -> dict:
    """The context a pausing step saves: the user-visible keys, plus where the
    run is in its loops (if anywhere)."""
    snap: dict[str, Any] = {k: v for k, v in context.items() if not k.startswith("_")}
    stack = context.get(LOOP_STACK_KEY)
    if stack:
        snap[SNAPSHOT_KEY] = stack
    return snap


def split_snapshot(snapshot: dict | None) -> tuple[dict, list[dict]]:
    """(context to restore, loop stack) from a pause snapshot."""
    snap = dict(snapshot or {})
    stack = snap.pop(SNAPSHOT_KEY, None) or []
    return snap, [dict(f) for f in stack if isinstance(f, dict)]


def without_loop_state(context: dict | None) -> dict:
    """A snapshot as user code should see it (e.g. the context a runtime runs a
    Python step against) — the loop bookkeeping removed."""
    return {k: v for k, v in (context or {}).items() if k != SNAPSHOT_KEY}


def without_loop_lists(grounding: dict, stack: list[dict] | None) -> dict:
    """`grounding` with the list each enclosing loop goes through swapped for
    a short note — for context handed to a model inside a loop body.

    A saved agent gets the workflow context as grounding, and inside a loop
    that includes the whole list being looped over: every agent call for one
    invoice carried all 233 pending invoices — over 100k tokens a call, sent
    again on each of its tool calls. The item in hand is there under the
    loop's item variable; a prompt that really needs the list can still name
    it (`{{context.pending.invoices}}`)."""
    lists = [
        (f["items"], f) for f in (stack or [])
        if isinstance(f, dict) and isinstance(f.get("items"), list) and f["items"]
    ]
    if not lists:
        return grounding

    def note(frame: dict) -> str:
        n = len(frame["items"])
        return (
            f"[the {n} items this loop goes through — left out; this pass is handling "
            f"`{frame.get('item_var') or 'item'}`, item {int(frame.get('index') or 0) + 1} of {n}]"
        )

    def strip(value: Any, depth: int) -> Any:
        if isinstance(value, list):
            for items, frame in lists:
                if len(value) == len(items) and value == items:
                    return note(frame)
            return value
        if isinstance(value, dict) and depth < 4:
            return {k: strip(v, depth + 1) for k, v in value.items()}
        return value

    return strip(grounding, 0)
