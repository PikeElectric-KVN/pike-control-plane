"""A workflow's canvas drawing (`workflows.flow_graph`), kept in step with its steps.

A workflow is stored twice: `workflow_steps` — what the engine runs — and
`flow_graph`, the React Flow drawing the builder UI renders. The editor reads
ONLY the drawing, and its Save deletes every step and rebuilds them from it.

So any change made to the steps without redrawing is undone by the next editor
Save. The App Builder's step tools (update/add/delete step, set python code)
did exactly that: a user who opened the workflow and pressed Save got back the
workflow as it was first drawn, with only their own edits on top — steps the
AI had deleted came back too.

The steps are the source of truth. Everything here rebuilds the drawing from
them, keeping each node where the user put it, and stamps it with a
fingerprint of the steps it was drawn from (`_steps_hash`) so a stale drawing
is detectable later.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

RF_TYPE_BY_NODE_TYPE = {
    "action":   "actionNode",
    "if_else":  "ifElseNode",
    "switch":   "switchNode",
    "loop":     "loopNode",
    "parallel": "parallelNode",
    "end":      "endNode",
}

# Source-handle id for the "default fall-through" edge each node_type exposes
# on the canvas. The frontend node components (IfElseNode, SwitchNode,
# LoopNode, ParallelNode in WorkflowBuilderPage.tsx) declare named handles —
# React Flow refuses to render an edge whose sourceHandle doesn't match a real
# handle id. action / if_else / end use the default (unnamed) handle.
_DEFAULT_HANDLE_FOR: dict[str, str | None] = {
    "loop":     "exit",
    "switch":   "default",
    "parallel": "after",
}

HASH_KEY = "_steps_hash"


def steps_fingerprint(steps: Iterable[Any]) -> str:
    """A hash of everything about the steps that the drawing mirrors — ids,
    types, labels, configs and links, trigger included. Positions are left
    out: moving a node isn't a change to the workflow."""
    rows = sorted(
        (
            str(s.id), s.node_type or "", s.label or "", s.action_type or "",
            s.action_config or {}, s.next_step_id or "", s.branches or [], s.loop_config or {},
        )
        for s in steps
    )
    return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()


def synthesize_flow_graph(
    nodes: list,
    *,
    head_id: str | None = None,
    positions: dict[str, dict] | None = None,
) -> dict:
    """Build a React Flow drawing from step-like objects (WorkflowNodeIn or
    WorkflowStep rows — anything with id, node_type, label, action_type,
    action_config, next_step_id, branches, loop_config, position_x/y).

    `head_id` is the first step (the trigger's target); without it the head is
    the non-end node nothing points to. `positions` ({node id: {x, y}}) keeps
    nodes where an earlier drawing had them; a node it doesn't cover uses its
    own position_x/y, or is stacked in a column below the rest.
    """
    positions = positions or {}
    start_pos = positions.get("__start__") or {"x": 100, "y": 50}
    rf_nodes: list[dict] = [{
        "id": "__start__",
        "type": "startNode",
        "position": start_pos,
        "data": {"label": "Start"},
    }]
    rf_edges: list[dict] = []

    placed_ys = [float(p.get("y", 0)) for p in positions.values() if isinstance(p, dict)]
    next_free_y = (max(placed_ys) + 180.0) if placed_ys else None
    for idx, node in enumerate(nodes):
        pos = positions.get(str(node.id))
        if pos is None:
            if node.position_x or node.position_y:
                pos = {"x": float(node.position_x or 250.0), "y": float(node.position_y or 0.0)}
            elif next_free_y is not None:
                pos = {"x": 250.0, "y": next_free_y}
                next_free_y += 180.0
            else:
                pos = {"x": 250.0, "y": 180.0 + idx * 180.0}
        rf_nodes.append({
            "id": node.id,
            "type": RF_TYPE_BY_NODE_TYPE.get(node.node_type, "actionNode"),
            "position": pos,
            "data": {
                "nodeType": node.node_type,
                "label": node.label or node.action_type or node.node_type,
                "actionType": node.action_type,
                "actionConfig": node.action_config or {},
                "branches": node.branches,
                "loopConfig": node.loop_config,
            },
        })

    if head_id is None:
        referenced: set[str] = set()
        for n in nodes:
            if n.next_step_id:
                referenced.add(n.next_step_id)
            for b in (n.branches or []):
                tgt = b.get("next_step_id") if isinstance(b, dict) else None
                if tgt:
                    referenced.add(tgt)
            if n.loop_config and isinstance(n.loop_config, dict):
                body = n.loop_config.get("body_step_id")
                if body:
                    referenced.add(body)
        head = next((n for n in nodes if n.id not in referenced and n.node_type != "end"), None)
        head_id = head.id if head else None
    if head_id:
        rf_edges.append({
            "id": f"e_start_{head_id}",
            "source": "__start__",
            "target": head_id,
            "sourceHandle": None,
            "targetHandle": None,
        })

    for n in nodes:
        if n.next_step_id:
            rf_edges.append({
                "id": f"e_{n.id}_{n.next_step_id}",
                "source": n.id,
                "target": n.next_step_id,
                "sourceHandle": _DEFAULT_HANDLE_FOR.get(n.node_type),
                "targetHandle": None,
            })
        for i, b in enumerate(n.branches or []):
            if not isinstance(b, dict):
                continue
            tgt = b.get("next_step_id")
            if tgt:
                # Frontend convention is `branch-{i}` (hyphen). The branch's
                # human label ("Yes"/"No"/"Case 1") is for display only —
                # using it as a handle id makes React Flow drop the edge.
                rf_edges.append({
                    "id": f"e_{n.id}_b{i}_{tgt}",
                    "source": n.id,
                    "target": tgt,
                    "sourceHandle": f"branch-{i}",
                    "targetHandle": None,
                })
        if n.loop_config and isinstance(n.loop_config, dict):
            body = n.loop_config.get("body_step_id")
            if body:
                rf_edges.append({
                    "id": f"e_{n.id}_loop_{body}",
                    "source": n.id,
                    "target": body,
                    "sourceHandle": "body",
                    "targetHandle": None,
                })

    return {"nodes": rf_nodes, "edges": rf_edges}


def graph_from_steps(steps: list, existing: dict | None = None) -> dict:
    """The drawing for a workflow's current steps, positioned like `existing`."""
    trigger = next((s for s in steps if s.node_type == "trigger"), None)
    body = [s for s in steps if s.node_type != "trigger"]
    positions = {
        str(n.get("id")): n.get("position")
        for n in ((existing or {}).get("nodes") or [])
        if isinstance(n, dict) and isinstance(n.get("position"), dict)
    }
    graph = synthesize_flow_graph(
        body, head_id=trigger.next_step_id if trigger else None, positions=positions,
    )
    graph[HASH_KEY] = steps_fingerprint(steps)
    return graph


def _legacy_drift(steps: list, graph: dict) -> bool:
    """For a drawing saved before fingerprints: do its nodes still describe
    the steps? Node-level only (ids, types, labels, configs) — what an editor
    Save turns back into steps and therefore what it would revert."""
    by_id = {
        str(n.get("id")): (n.get("data") or {})
        for n in (graph.get("nodes") or [])
        if isinstance(n, dict) and n.get("id") != "__start__"
    }
    body = [s for s in steps if s.node_type != "trigger"]
    if set(by_id) != {str(s.id) for s in body}:
        return True
    for s in body:
        d = by_id[str(s.id)]
        if (
            d.get("nodeType") != s.node_type
            or (d.get("actionType") or None) != (s.action_type or None)
            or (d.get("actionConfig") or {}) != (s.action_config or {})
            or (d.get("label") or None) not in (s.label or None, s.action_type, s.node_type)
        ):
            return True
    return False


def needs_redraw(steps: list, graph: dict | None) -> bool:
    """True when the stored drawing no longer matches the steps."""
    if not steps:
        return False
    if not graph or not graph.get("nodes"):
        return True
    stamp = graph.get(HASH_KEY)
    if stamp:
        return stamp != steps_fingerprint(steps)
    return _legacy_drift(steps, graph)
