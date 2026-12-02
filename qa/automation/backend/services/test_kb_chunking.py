"""Table-aware chunking (_chunk_spans / _table_regions).

Tables — DI's HTML <table> blocks and GFM pipe-line runs — must never split
across chunks: a table the window can't hold is pushed whole into the next
chunk, a chunk may grow to _TABLE_SWALLOW_FACTOR × size to contain one, and
only tables beyond that split, on row boundaries. Plain-text behavior keeps
the paragraph/sentence boundary preference. Pure functions — no DB.
"""
from __future__ import annotations

from app.services.kb_ingestion_service import (
    _TABLE_SWALLOW_FACTOR,
    _chunk_spans,
    _table_regions,
)


def _texts(spans):
    return [piece for piece, _, _ in spans]


def _html_table(rows: int, cell: str = "cell") -> str:
    body = "".join(f"<tr><td>{cell} {i}</td><td>{cell * 3} {i}</td></tr>\n" for i in range(rows))
    return f"<table>\n{body}</table>"


PROSE = "The quick brown fox jumps over the lazy dog near the river bank. "


class TestTableRegions:
    def test_html_and_pipe_tables_detected_with_offsets(self):
        table = _html_table(2)
        pipe = "| a | b |\n|---|---|\n| 1 | 2 |\n"
        body = f"before\n\n{table}\n\nmiddle\n\n{pipe}\nafter"
        regions = _table_regions(body)
        assert len(regions) == 2
        assert body[regions[0][0]:regions[0][1]] == table
        assert body[regions[1][0]:regions[1][1]] == pipe

    def test_single_pipe_line_is_not_a_table(self):
        assert _table_regions("text with | a pipe\nmore text") == []

    def test_no_tables(self):
        assert _table_regions(PROSE * 10) == []


class TestTableAwareChunking:
    def test_small_table_never_split(self):
        # Prose sized so a naive 1000-char window would cut mid-table.
        table = _html_table(12)          # ~700 chars
        body = PROSE * 12 + "\n\n" + table + "\n\n" + PROSE * 12
        chunks = _texts(_chunk_spans(body, 1000, 150))
        assert len(chunks) >= 2
        for c in chunks:
            assert c.count("<table") == c.count("</table>")
        assert sum(1 for c in chunks if table in c) == 1

    def test_table_larger_than_window_swallowed_whole(self):
        table = _html_table(40)          # ~2400 chars > size, < size × factor
        assert len(table) <= 1000 * _TABLE_SWALLOW_FACTOR
        body = PROSE * 5 + "\n\n" + table + "\n\n" + PROSE * 5
        spans = _chunk_spans(body, 1000, 150)
        holders = [piece for piece, _, _ in spans if "<table>" in piece]
        assert len(holders) == 1
        assert table in holders[0]       # grew past `size` to keep it whole

    def test_giant_table_splits_on_row_boundaries(self):
        table = _html_table(80)          # ~4900 chars > size × factor
        assert len(table) > 1000 * _TABLE_SWALLOW_FACTOR
        body = PROSE * 10 + "\n\n" + table + "\n\n" + PROSE * 10
        chunks = _texts(_chunk_spans(body, 1000, 150))
        table_chunks = [c for c in chunks if "<tr>" in c or "</tr>" in c]
        assert len(table_chunks) >= 2    # it did split
        for c in table_chunks:
            assert c.count("<tr>") == c.count("</tr>")  # whole rows only

    def test_no_overlap_back_into_a_table(self):
        table = _html_table(40)
        body = PROSE * 5 + "\n\n" + table + "\n\n" + PROSE * 20
        chunks = _texts(_chunk_spans(body, 1000, 150))
        after = [c for c in chunks[chunks.index(next(c for c in chunks if "</table>" in c)) + 1:]]
        assert all("</tr>" not in c and "</table>" not in c for c in after)

    def test_pipe_table_kept_whole(self):
        pipe = "| Item | Qty | Price |\n|---|---|---|\n" + "".join(
            f"| widget {i} | {i} | ${i}.00 |\n" for i in range(20))
        body = PROSE * 14 + "\n\n" + pipe + "\n" + PROSE * 14
        chunks = _texts(_chunk_spans(body, 1000, 150))
        holders = [c for c in chunks if "| Item |" in c]
        assert len(holders) == 1
        assert "| widget 19 |" in holders[0]

    def test_plain_text_boundary_preference_unchanged(self):
        body = PROSE * 40                # no tables at all
        spans = _chunk_spans(body, 1000, 150)
        assert all(piece.endswith(".") for piece, _, _ in spans[:-1])
        # Offsets remain usable for page mapping.
        for piece, start, end in spans:
            assert body[start:end].strip() == piece

    def test_progress_when_tiny_prose_precedes_table(self):
        # Chunk squeezed short by a pushed-out table must not crawl and emit
        # one-character slivers.
        table = _html_table(15)
        body = PROSE * 15 + "\n\n" + "x" * 5 + "\n\n" + table
        chunks = _texts(_chunk_spans(body, 1000, 300))
        assert all(len(c) > 1 for c in chunks)
        assert sum(1 for c in chunks if "<table>" in c and "</table>" in c) == 1
