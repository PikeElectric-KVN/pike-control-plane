"""The `datetime` name pre-bound into user Python (workflow steps, tools).

It has always been the `datetime.datetime` class, so saved code calls
`datetime.now()` and `datetime.strptime(...)`. But the docs and the App Builder
prompt list it among the pre-imported *modules*, so generated code just as
naturally writes `datetime.date.today()` or `datetime.timedelta(days=1)` — and
on the class `datetime.date` is the instance method, so that died with
"'method_descriptor' object has no attribute 'today'".

`datetime` here is a subclass of the class that also carries the module's
names, so both spellings work. `date`, `time` and `tzinfo` are the names the
class and the module disagree on: read from the class they are the module's
types, read from an instance they stay the `.date()` / `.time()` methods and
the `.tzinfo` attribute.
"""
from __future__ import annotations

import datetime as _dt_module
from typing import Any


class _ClassOrInstance:
    """Descriptor: `owner_value` on the class, the base attribute on instances."""

    def __init__(self, owner_value: Any, name: str) -> None:
        self._owner_value = owner_value
        self._base = _dt_module.datetime.__dict__[name]

    def __get__(self, obj: Any, objtype: type | None = None) -> Any:
        if obj is None:
            return self._owner_value
        return self._base.__get__(obj, objtype)


class _DatetimeMeta(type):
    # `isinstance(value, datetime)` must stay true for the plain datetimes that
    # come back from the database, the json/date helpers, and arithmetic.
    def __instancecheck__(cls, obj: Any) -> bool:
        return isinstance(obj, _dt_module.datetime)

    def __subclasscheck__(cls, sub: type) -> bool:
        return issubclass(sub, _dt_module.datetime)


class datetime(_dt_module.datetime, metaclass=_DatetimeMeta):  # noqa: N801 — mirrors the stdlib name
    __slots__ = ()

    date = _ClassOrInstance(_dt_module.date, "date")
    time = _ClassOrInstance(_dt_module.time, "time")
    tzinfo = _ClassOrInstance(_dt_module.tzinfo, "tzinfo")
    timedelta = _dt_module.timedelta
    timezone = _dt_module.timezone
    MINYEAR = _dt_module.MINYEAR
    MAXYEAR = _dt_module.MAXYEAR
    UTC = _dt_module.timezone.utc


# `datetime.datetime.now()` — the module spelling of the class.
datetime.datetime = datetime  # type: ignore[attr-defined]
