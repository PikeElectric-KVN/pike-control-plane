"""Workflow action: evaluate a boolean condition and optionally stop or skip steps.

Supports two evaluation modes:

  - **Expression** (legacy): Python boolean expression with `record` / `context`
    in scope. Kept for backward compatibility.
  - **Rule reference** (Phase D of the rules engine): set ``rule_id`` on the
    action config. The named rule's predicate is evaluated against the current
    record + context; the branch follows the true path on PASS (0 rows
    returned) and the false path on FAIL (>=1 rows returned). Rule severity
    is ignored here — workflows treat any non-pass evaluation as "false".
"""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logger import get_logger

logger = get_logger(__name__)


async def if_condition_action(
    action_config: dict,
    record: dict,
    context: dict,
    db: AsyncSession,
) -> dict:
    """Evaluate the condition (rule-based or expression-based) and route.

    action_config keys:
      rule_id            – Optional rule id from the rules library. When set,
                           the rule's predicate is evaluated; ``expression``
                           is ignored.
      expression         – Python boolean expression string (legacy fallback).
      skip_count         – How many steps to skip when the condition is False.
                           -1 (default) = stop the entire workflow.
                            N >= 0      = skip N subsequent steps, then continue.
    """
    skip_count = int(action_config.get("skip_count", -1))
    rule_id = action_config.get("rule_id")

    if rule_id:
        condition_met, label = await _evaluate_via_rule(
            rule_id=str(rule_id), record=record, context=context, db=db,
        )
    else:
        expression = str(action_config.get("expression", "False"))
        try:
            # Minimal safe namespace – no builtins, only record/context
            result = eval(expression, {"__builtins__": {}}, {"context": context, "record": record})
            condition_met = bool(result)
        except Exception as exc:
            raise RuntimeError(f"if_condition expression error: {exc}") from exc
        label = f"Condition '{expression}'"

    if condition_met:
        return {"logs": f"{label} → True, continuing"}

    if skip_count == -1:
        return {
            "__stop__": True,
            "logs": f"{label} → False, stopping workflow",
        }

    return {
        "__skip__": skip_count,
        "logs": f"{label} → False, skipping {skip_count} step(s)",
    }


async def _evaluate_via_rule(
    *, rule_id: str, record: dict, context: dict, db: AsyncSession,
) -> tuple[bool, str]:
    """Look up the rule and evaluate it. Returns ``(condition_met, label)``.

    A rule that fails (returns rows) translates to ``condition_met=False`` so
    the failing-rule path mirrors a False expression: the workflow either
    stops or skips downstream steps.
    """
    from app.services.rule_service import RuleService

    service = RuleService(db)
    rule = await service.get_rule(rule_id)
    # Merge record + context into one dict that rule params can look up.
    # If a workflow step needs to override a value, it can write a key into
    # `context` (or set up a more explicit binding in a later phase).
    params: dict = {}
    for k, v in (record or {}).items():
        params[k] = v
    for k, v in (context or {}).items():
        params[k] = v

    outcome = await service.evaluate_rule(rule, params=params, row=record or {})
    fails = bool(outcome.get("fails"))
    label = f"Rule '{rule.name}'"
    # `condition_met` is True when the rule PASSES (no rows returned), so a
    # workflow that branches on "all good" continues, and one that branches
    # on "something is wrong" should attach a rule that returns rows when
    # there's a problem and follow the False path.
    return (not fails, label)
