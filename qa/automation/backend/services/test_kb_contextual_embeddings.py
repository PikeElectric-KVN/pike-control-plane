"""Contextual embeddings for auto-chunked KB docs (TC-kb-022 / TC-kb-023).

The embed input for an auto chunk is `title — heading breadcrumb\n\ncontent`;
breadcrumbs come from ATX markdown headings with level-stack semantics, skip
headings inside table regions, and are capped per-segment and in total. When
nothing would be added the composition returns None so `content` is embedded
verbatim and embed_text stays NULL. Pure functions — no DB.
"""
from __future__ import annotations

from app.services.kb_ingestion_service import (
    _CRUMB_MAX,
    _CRUMB_SEGMENT_MAX,
    _TITLE_MAX,
    _compose_embed_input,
    _crumb_for_offset,
    _heading_breadcrumbs,
)


def _crumb_at(body: str, pos: int) -> str | None:
    offsets, crumbs = _heading_breadcrumbs(body)
    return _crumb_for_offset(offsets, crumbs, pos)


class TestHeadingBreadcrumbs:
    def test_level_stack_chain_and_sibling_replacement(self):
        body = (
            "# Doc\n\n"
            "## Section A\n\n"
            "### Sub A1\n\ntext\n\n"
            "## Section B\n\ntext\n\n"
            "# Part Two\n\ntext\n"
        )
        offsets, crumbs = _heading_breadcrumbs(body)
        assert crumbs == [
            "Doc",
            "Doc > Section A",
            "Doc > Section A > Sub A1",
            "Doc > Section B",       # sibling H2 replaces prior H2 + its H3 child
            "Part Two",              # new H1 resets the stack
        ]
        assert offsets == sorted(offsets)
        # Offsets point at the heading lines themselves.
        assert body[offsets[2]:].startswith("### Sub A1")

    def test_skipped_levels(self):
        body = "# Top\n\n### Deep\n\ntext\n"
        _, crumbs = _heading_breadcrumbs(body)
        assert crumbs == ["Top", "Top > Deep"]

    def test_non_headings_ignored(self):
        body = "#tag no space\n\n####### seven hashes\n\nplain text\n"
        assert _heading_breadcrumbs(body) == ([], [])

    def test_heading_inside_table_region_ignored(self):
        table = "<table>\n<tr><td>\n# Not A Heading\n</td></tr>\n</table>"
        body = f"# Real\n\n{table}\n\ntext after the table\n"
        _, crumbs = _heading_breadcrumbs(body)
        assert crumbs == ["Real"]
        assert _crumb_at(body, len(body) - 5) == "Real"

    def test_segment_cap(self):
        long = "H " * 200  # 400 chars, one heading
        _, crumbs = _heading_breadcrumbs(f"# {long}\n\ntext\n")
        assert len(crumbs) == 1
        assert len(crumbs[0]) == _CRUMB_SEGMENT_MAX

    def test_total_cap_keeps_deepest_segments(self):
        parts = [f"Heading level {i} " + "x" * 90 for i in range(1, 6)]
        body = "\n\n".join(f"{'#' * i} {p}" for i, p in enumerate(parts, start=1)) + "\n\ntext\n"
        _, crumbs = _heading_breadcrumbs(body)
        deepest = crumbs[-1]
        assert len(deepest) <= _CRUMB_MAX
        assert deepest.startswith("… > ")
        # The deepest (most specific) segments survive; the shallowest were dropped.
        assert parts[-1][:_CRUMB_SEGMENT_MAX] in deepest
        assert parts[0][:_CRUMB_SEGMENT_MAX] not in deepest


class TestCrumbForOffset:
    def test_chunk_at_heading_offset_gets_it_and_before_first_gets_none(self):
        body = "preamble before any heading\n\n# First\n\nbody text\n\n## Second\n\nmore\n"
        first = body.index("# First")
        second = body.index("## Second")
        assert _crumb_at(body, 0) is None                 # before the first heading
        assert _crumb_at(body, first) == "First"          # exactly at a heading
        assert _crumb_at(body, second - 1) == "First"
        assert _crumb_at(body, second) == "First > Second"
        assert _crumb_at(body, len(body) - 1) == "First > Second"


class TestComposeEmbedInput:
    def test_title_and_crumb(self):
        out = _compose_embed_input("spec.pdf", "A > B", "chunk body")
        assert out == "spec.pdf — A > B\n\nchunk body"

    def test_title_only(self):
        assert _compose_embed_input("spec.pdf", None, "c") == "spec.pdf\n\nc"

    def test_crumb_only_for_untitled(self):
        assert _compose_embed_input("Untitled", "A > B", "c") == "A > B\n\nc"

    def test_none_when_nothing_to_add(self):
        assert _compose_embed_input("Untitled", None, "c") is None
        assert _compose_embed_input("", None, "c") is None
        assert _compose_embed_input("   ", None, "c") is None

    def test_title_cap(self):
        out = _compose_embed_input("t" * 500, None, "c")
        assert out == "t" * _TITLE_MAX + "\n\nc"
