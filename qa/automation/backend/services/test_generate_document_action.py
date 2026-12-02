"""Unit tests for the generate_document workflow action's pure helpers:
template validation (zip-bomb guards), markdown→docx mapping, output-filename
building, and image sizing. No DB, no blob storage — see
integration/test_workflows_and_nodes.py::TestGenerateDocumentAction for the
handler + engine + API coverage.
"""
from __future__ import annotations

import io
import zipfile

import pytest

from app.workflow.actions.generate_document_action import (
    DOCX_MIME,
    _apply_style,
    _build_output_filename,
    _default_image_width_mm,
    _md_to_docx,
    _template_uses_images,
    _validate_template,
)


def _docx_bytes(*paragraphs: str) -> bytes:
    from docx import Document

    doc = Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ── _validate_template ────────────────────────────────────────────────────────
class TestValidateTemplate:
    def test_accepts_real_docx(self):
        _validate_template(_docx_bytes("hi"), content_type=DOCX_MIME, filename="t.docx")

    def test_accepts_by_extension_when_mime_generic(self):
        _validate_template(
            _docx_bytes("hi"), content_type="application/octet-stream", filename="t.docx")

    def test_rejects_wrong_type(self):
        with pytest.raises(ValueError, match="must be a .docx"):
            _validate_template(b"%PDF-1.4", content_type="application/pdf", filename="t.pdf")

    def test_rejects_non_zip_bytes(self):
        with pytest.raises(ValueError, match="not a valid"):
            _validate_template(b"garbage", content_type=DOCX_MIME, filename="t.docx")

    def test_rejects_zip_without_document_xml(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("something.txt", "x")
        with pytest.raises(ValueError, match="word/document.xml"):
            _validate_template(buf.getvalue(), content_type=DOCX_MIME, filename="t.docx")

    def test_rejects_too_many_entries(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("word/document.xml", "<w/>")
            for i in range(2001):
                zf.writestr(f"junk/{i}.txt", "x")
        with pytest.raises(ValueError, match="too many entries"):
            _validate_template(buf.getvalue(), content_type=DOCX_MIME, filename="t.docx")

    def test_rejects_zip_bomb_uncompressed_size(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("word/document.xml", "<w/>")
            zf.writestr("bomb.bin", b"\0" * (101 * 1024 * 1024))
        with pytest.raises(ValueError, match="uncompressed size"):
            _validate_template(buf.getvalue(), content_type=DOCX_MIME, filename="t.docx")

    def test_rejects_oversize_template(self):
        # size guard fires before zip parsing — fake bytes are fine
        with pytest.raises(ValueError, match="15MB"):
            _validate_template(
                b"\0" * (15 * 1024 * 1024 + 1), content_type=DOCX_MIME, filename="t.docx")


# ── _template_uses_images ─────────────────────────────────────────────────────
class TestTemplateUsesImages:
    def test_plain_template_false(self):
        assert _template_uses_images(_docx_bytes("no pictures here")) is False

    def test_image_filter_true(self):
        assert _template_uses_images(_docx_bytes("{{ logo | image }}")) is True


# ── _build_output_filename ────────────────────────────────────────────────────
class TestBuildOutputFilename:
    def test_default_uses_workflow_name_and_date(self):
        name = _build_output_filename(None, {}, {"_workflow_name": "Quote Gen"})
        assert name.startswith("Quote_Gen-")  # sanitizer swaps the space
        assert name.endswith(".docx")

    def test_tokens_render_and_sanitize(self):
        name = _build_output_filename(
            "Report {{record.customer}}.docx", {"customer": "Acme/Ltd"}, {})
        assert name == "Report_Acme_Ltd.docx"

    def test_docx_extension_forced(self):
        assert _build_output_filename("quote", {}, {}).endswith("quote.docx")
        assert _build_output_filename("quote.pdf", {}, {}) == "quote.pdf.docx"

    def test_path_components_stripped(self):
        assert "/" not in _build_output_filename("../../etc/passwd", {}, {})


# ── image sizing ──────────────────────────────────────────────────────────────
class TestImageSizing:
    def test_natural_size_at_96dpi(self):
        assert _default_image_width_mm(96) == pytest.approx(25.4)

    def test_capped_at_page_width(self):
        assert _default_image_width_mm(100_000) == 160.0


# ── _md_to_docx ───────────────────────────────────────────────────────────────
class TestMdToDocx:
    def _render(self, md: str):
        from docx import Document

        doc = Document()
        _md_to_docx(md, doc)
        return doc

    def test_headings_map_to_heading_styles(self):
        doc = self._render("# One\n\n### Three")
        styles = [(p.style.name, p.text) for p in doc.paragraphs]
        assert ("Heading 1", "One") in styles
        assert ("Heading 3", "Three") in styles

    def test_inline_formatting(self):
        doc = self._render("plain **bold** *ital* `code`")
        (p,) = doc.paragraphs
        runs = {r.text: r for r in p.runs}
        assert runs["bold"].bold
        assert runs["ital"].italic
        assert runs["code"].font.name == "Consolas"
        assert not runs["plain "].bold and not runs["plain "].italic

    def test_links_become_text_with_url(self):
        doc = self._render("see [docs](https://example.com) now")
        assert doc.paragraphs[0].text == "see docs (https://example.com) now"

    def test_lists_bullet_and_ordered(self):
        doc = self._render("- a\n- b\n\n1. x\n2. y")
        styles = [(p.style.name, p.text) for p in doc.paragraphs]
        assert ("List Bullet", "a") in styles and ("List Bullet", "b") in styles
        assert ("List Number", "x") in styles and ("List Number", "y") in styles

    def test_code_block_is_monospace(self):
        doc = self._render("```\nline1\nline2\n```")
        (p,) = doc.paragraphs
        assert "line1" in p.text and "line2" in p.text
        assert all(r.font.name == "Consolas" for r in p.runs if r.text.strip())

    def test_hard_break_inside_paragraph(self):
        doc = self._render("first  \nsecond")
        (p,) = doc.paragraphs
        assert "first" in p.text and "second" in p.text

    def test_raw_html_emitted_as_text_not_markup(self):
        doc = self._render("<div onclick='x'>hi</div>")
        joined = "\n".join(p.text for p in doc.paragraphs)
        assert "<div" in joined  # literal text, not parsed markup

    def test_apply_style_missing_style_returns_false(self):
        from docx import Document

        p = Document().add_paragraph()
        assert _apply_style(p, "No Such Style Anywhere") is False
        assert _apply_style(p, "Heading 1") is True

    def test_empty_input_adds_nothing(self):
        doc = self._render("")
        assert len(doc.paragraphs) == 0

    # ── GFM pipe tables ──────────────────────────────────────────────────────
    _TABLE_MD = (
        "| Ref | Requirement | Compliance |\n"
        "|-----|:-----------:|-----------:|\n"
        "| 2.1 | Submit in **PDF** | Full |\n"
        "| 2.2 | Cover letter | Partial |"
    )

    def test_pipe_table_becomes_real_table(self):
        doc = self._render(self._TABLE_MD)
        (table,) = doc.tables
        assert (len(table.rows), len(table.columns)) == (3, 3)
        assert [c.text for c in table.rows[0].cells] == ["Ref", "Requirement", "Compliance"]
        assert [c.text for c in table.rows[2].cells] == ["2.2", "Cover letter", "Partial"]

    def test_table_header_bold_body_not(self):
        doc = self._render(self._TABLE_MD)
        table = doc.tables[0]
        assert all(r.bold for c in table.rows[0].cells for r in c.paragraphs[0].runs if r.text)
        ref_runs = table.rows[1].cells[0].paragraphs[0].runs
        assert not any(r.bold for r in ref_runs)
        # inline markdown still formats inside cells
        pdf_run = next(
            r for r in table.rows[1].cells[1].paragraphs[0].runs if r.text == "PDF")
        assert pdf_run.bold

    def test_table_column_alignment(self):
        from docx.enum.text import WD_ALIGN_PARAGRAPH

        doc = self._render(self._TABLE_MD)
        table = doc.tables[0]
        assert table.rows[1].cells[1].paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.CENTER
        assert table.rows[1].cells[2].paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.RIGHT
        assert table.rows[1].cells[0].paragraphs[0].alignment is None

    def test_table_borders_shading_and_width(self):
        doc = self._render(self._TABLE_MD)
        xml = doc.tables[0]._tbl.xml
        assert "tblBorders" in xml and 'w:val="single"' in xml
        assert xml.count('w:fill="EEF2F6"') == 3  # header cells only
        assert 'w:w="5000"' in xml and 'w:type="pct"' in xml

    def test_text_flows_around_table(self):
        doc = self._render(f"before\n\n{self._TABLE_MD}\n\nafter")
        texts = [p.text for p in doc.paragraphs if p.text]
        assert texts == ["before", "after"]
        assert len(doc.tables) == 1

    def test_adjacent_tables_stay_separate(self):
        two = f"{self._TABLE_MD}\n\n{self._TABLE_MD}"
        doc = self._render(two)
        # spacer paragraph between <w:tbl> elements keeps Word from merging them
        assert len(doc.tables) == 2

    def test_pipe_text_without_separator_stays_literal(self):
        doc = self._render("| not | a | table |\njust prose")
        assert len(doc.tables) == 0
        assert "| not | a | table |" in "\n".join(p.text for p in doc.paragraphs)
