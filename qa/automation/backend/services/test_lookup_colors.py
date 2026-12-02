"""Tests for per-option status colors on lookups.

A lookup option may carry a `color` ("#RRGGBB") so every surface that renders
that lookup — grid cell, picker, report table, dashboard widget, record drawer —
draws it as a colored chip. It's stored as an extra key inside the existing
`options` JSON, which is why there's no migration for it.

The rule these tests pin: `color` is a PRESENTATION hint, not a column the user
authored. For a static lookup it must land on `LookupOption.color` and stay OUT
of `extras`, or it would surface as a mappable "color" column in the lookup
editor and the field auto-populate picker.

`resolve()` never touches the session on the static branch, so these run without
a database.
"""
from __future__ import annotations

from app.models.lookup import Lookup
from app.services.lookup_service import LookupService


def static_lookup(options: list[dict]) -> Lookup:
    return Lookup(
        app_id="app-1", name="Status", lookup_type="static", options=options,
    )


async def resolve(options: list[dict]):
    # Static resolution is pure — no session needed, hence the None.
    return await LookupService(None).resolve(static_lookup(options))


class TestStaticLookupColor:
    async def test_color_lands_on_the_option_and_not_in_extras(self):
        opts = await resolve([
            {"value": "open", "label": "Open", "color": "#22c55e", "owner": "ops"},
        ])
        assert len(opts) == 1
        assert opts[0].color == "#22c55e"
        assert "color" not in opts[0].extras

    async def test_other_extras_still_come_through(self):
        """Excluding `color` must not disturb genuine user-authored columns."""
        opts = await resolve([
            {"value": "open", "label": "Open", "color": "#22c55e", "owner": "ops", "sla": "2d"},
        ])
        assert opts[0].extras == {"owner": "ops", "sla": "2d"}

    async def test_an_uncolored_option_resolves_to_none(self):
        """The render path checks `option.color` to decide chip vs plain text,
        so an uncolored lookup has to come back None — that's what keeps
        existing lookups looking exactly as they did."""
        opts = await resolve([{"value": "open", "label": "Open"}])
        assert opts[0].color is None
        assert opts[0].extras == {}

    async def test_empty_string_color_is_normalised_to_none(self):
        """The editor clears a swatch by writing "" rather than deleting the
        key; "" would otherwise render as a chip with no background."""
        opts = await resolve([{"value": "open", "label": "Open", "color": ""}])
        assert opts[0].color is None

    async def test_colors_are_per_option_not_per_lookup(self):
        opts = await resolve([
            {"value": "open", "label": "Open", "color": "#22c55e"},
            {"value": "blocked", "label": "Blocked", "color": "#ef4444"},
            {"value": "done", "label": "Done"},
        ])
        assert [o.color for o in opts] == ["#22c55e", "#ef4444", None]

    async def test_no_options_is_not_an_error(self):
        assert await resolve([]) == []
