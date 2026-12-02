"""`parse_sections` must drop delimiters the model invented.

The three sections are introduced by marker lines, and HTML and CSS each stop at
the next marker. JS has no such luck: it is LAST, so its slice runs to the end of
the reply and swallows anything the model appended. Models routinely close a
block they were never told to close (`<<<PIKE:JS-END>>>`) or sign off in prose,
and either one lands inside the saved script.

That is not a cosmetic flaw. A SyntaxError stops the browser executing *any* of
the file, so the page renders its static skeleton, never populates, and logs
nothing that points back at generation — it looks like a bad page rather than a
bad save. One section in the dev database ("Priority Queue") was dead on arrival
exactly this way, its script ending `})();\n<<<PIKE:JS-END>>>`.

The prompt now forbids a closing marker, but the prompt is a request and the
parser is a guarantee, so the guard lives here too.
"""
from __future__ import annotations

from app.services import custom_page_service as cps


def _wrap(html: str = "<div></div>", css: str = "a{}", js: str = "var a=1;") -> str:
    return f"{cps.M_HTML}\n{html}\n{cps.M_CSS}\n{css}\n{cps.M_JS}\n{js}"


def test_invented_js_closer_is_stripped():
    """The exact shape that corrupted Priority Queue."""
    out = cps.parse_sections(_wrap(js="(function(){\n  start();\n})();\n<<<PIKE:JS-END>>>"))
    assert "PIKE" not in out["js"]
    assert out["js"].endswith("})();")


def test_trailing_prose_after_a_stray_marker_is_dropped():
    out = cps.parse_sections(
        _wrap(js="var a = 1;\n<<<PIKE:DONE>>>\nLet me know if you'd like changes!")
    )
    assert out["js"] == "var a = 1;"


def test_invented_closer_on_html_is_stripped():
    """HTML is bounded by the CSS marker, so a closer lands *inside* the body —
    where it would render on the page as visible literal text."""
    out = cps.parse_sections(_wrap(html="<p>hi</p>\n<<<PIKE:HTML-END>>>"))
    assert out["html"] == "<p>hi</p>"


def test_real_left_shift_operator_survives():
    """The negative control. `<<` is valid JS; only `<<<PIKE:` at line start is a
    marker, so shifting must not be mistaken for a delimiter."""
    js = "var mask = 1 << 3;\nvar big = 1 <<  8;"
    assert cps.parse_sections(_wrap(js=js))["js"] == js


def test_clean_output_is_passed_through_untouched():
    out = cps.parse_sections(_wrap(html="<p>x</p>", css="p{color:red}", js="console.log(1);"))
    assert out == {"html": "<p>x</p>", "css": "p{color:red}", "js": "console.log(1);"}


def test_prompt_tells_the_model_not_to_invent_a_closer():
    """Parser and prompt have to agree, or the next model revision relearns it."""
    assert "do NOT invent one" in cps._SYSTEM_PROMPT
    assert "<<<PIKE:JS-END>>>" in cps._SYSTEM_PROMPT
