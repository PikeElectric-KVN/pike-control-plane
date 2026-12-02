"""Unit tests for the hybrid base64 / Files-API attachment parser.

Covers the four branches of `build_content_with_attachments`:
  • Small (≤ 5 MB) image / PDF → inline base64 source
  • Large (5 MB < n ≤ 32 MB) image / PDF → Files API upload, file_id source,
    `files-api-2025-04-14` beta in the returned token list
  • > 32 MB → ValidationError before any upload attempt
  • No attachments → plain string + empty beta list

The Anthropic client is mocked so tests never hit the network.
"""
from __future__ import annotations

import base64
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.errors import ValidationError
from app.services.attachment_parser import (
    FILES_API_BETA,
    HARD_ATTACHMENT_LIMIT,
    INLINE_BASE64_LIMIT,
    PDFS_BETA,
    build_content_with_attachments,
)


def _attachment(name: str, mime: str, raw: bytes) -> dict:
    return {"name": name, "type": mime, "data": base64.b64encode(raw).decode("ascii")}


def _mock_client_with_upload(file_id: str = "file_abc123") -> MagicMock:
    """Mock AsyncAnthropic with `.beta.files.upload` returning the given file_id."""
    client = MagicMock()
    client.beta = MagicMock()
    client.beta.files = MagicMock()
    metadata = MagicMock()
    metadata.id = file_id
    client.beta.files.upload = AsyncMock(return_value=metadata)
    return client


@pytest.mark.asyncio
class TestAttachmentParser:

    async def test_no_attachments_returns_raw_text_and_empty_betas(self):
        content, betas = await build_content_with_attachments("hello", None)
        assert content == "hello"
        assert betas == []

        content2, betas2 = await build_content_with_attachments("hi", [])
        assert content2 == "hi"
        assert betas2 == []

    async def test_small_image_stays_inline_base64(self):
        raw = b"\x89PNG\r\n\x1a\n" + b"x" * 1000  # 1 KB-ish, well under 5 MB
        content, betas = await build_content_with_attachments(
            "describe", [_attachment("logo.png", "image/png", raw)],
        )
        assert isinstance(content, list)
        assert content[0]["type"] == "image"
        assert content[0]["source"]["type"] == "base64"
        assert content[0]["source"]["media_type"] == "image/png"
        assert betas == []  # no Files API used

    async def test_small_pdf_uses_pdfs_beta_only(self):
        raw = b"%PDF-1.4\n" + b"x" * 1000
        content, betas = await build_content_with_attachments(
            "review", [_attachment("doc.pdf", "application/pdf", raw)],
        )
        assert content[0]["type"] == "document"
        assert content[0]["source"]["type"] == "base64"
        assert betas == [PDFS_BETA]
        assert FILES_API_BETA not in betas

    async def test_large_image_uploads_to_files_api(self):
        """An image just over the 5 MB cap must be uploaded, NOT inlined."""
        raw = b"\x89PNG\r\n\x1a\n" + b"x" * (INLINE_BASE64_LIMIT + 100)
        client = _mock_client_with_upload(file_id="file_LARGE_PNG")
        content, betas = await build_content_with_attachments(
            "big shot", [_attachment("big.png", "image/png", raw)],
            anthropic_client=client,
        )
        # The upload was called exactly once with the Files API beta.
        client.beta.files.upload.assert_awaited_once()
        kwargs = client.beta.files.upload.await_args.kwargs
        assert FILES_API_BETA in kwargs["betas"]
        # The returned block references the uploaded file_id, NOT base64.
        assert content[0]["type"] == "image"
        assert content[0]["source"] == {"type": "file", "file_id": "file_LARGE_PNG"}
        # Caller must apply the Files API beta when calling messages.create.
        assert FILES_API_BETA in betas

    async def test_large_pdf_uploads_and_carries_both_betas(self):
        """A PDF > 5 MB needs BOTH the Files API beta AND the PDFs beta."""
        raw = b"%PDF-1.4\n" + b"x" * (INLINE_BASE64_LIMIT + 100)
        client = _mock_client_with_upload(file_id="file_BIG_PDF")
        content, betas = await build_content_with_attachments(
            "summarize", [_attachment("big.pdf", "application/pdf", raw)],
            anthropic_client=client,
        )
        assert content[0]["type"] == "document"
        assert content[0]["source"] == {"type": "file", "file_id": "file_BIG_PDF"}
        # Order doesn't matter, but both must be present.
        assert set(betas) == {FILES_API_BETA, PDFS_BETA}

    async def test_over_hard_limit_raises_before_upload(self):
        """Anything over 32 MB must fail fast, NOT silently upload a giant file."""
        raw = b"\x89PNG\r\n\x1a\n" + b"x" * (HARD_ATTACHMENT_LIMIT + 1)
        client = _mock_client_with_upload()
        with pytest.raises(ValidationError) as exc:
            await build_content_with_attachments(
                "huge", [_attachment("huge.png", "image/png", raw)],
                anthropic_client=client,
            )
        msg = exc.value.message.lower()
        assert "huge.png" in exc.value.message
        assert "32" in msg or "exceeds" in msg
        # And critically, no upload was attempted.
        client.beta.files.upload.assert_not_awaited()

    async def test_large_image_without_client_raises_validation(self):
        """If a caller forgets to supply the anthropic_client, a > 5 MB image
        must raise a clean ValidationError instead of getting silently dropped
        or sent inline (and rejected by the API)."""
        raw = b"\x89PNG\r\n\x1a\n" + b"x" * (INLINE_BASE64_LIMIT + 100)
        with pytest.raises(ValidationError) as exc:
            await build_content_with_attachments(
                "big", [_attachment("big.png", "image/png", raw)],
                anthropic_client=None,
            )
        assert "files api" in exc.value.message.lower()

    async def test_text_attachment_inlines_first_20kb(self):
        """Plain text files still take the inline-as-text path, regardless of
        size, and don't trigger any Anthropic beta."""
        raw = b"hello world\n" * 200
        content, betas = await build_content_with_attachments(
            "see file", [_attachment("notes.txt", "text/plain", raw)],
        )
        assert any(b["type"] == "text" and "Reference file: notes.txt" in b["text"] for b in content)
        assert betas == []

    async def test_mixed_attachments_only_emit_required_betas(self):
        """Small image + large image + small PDF → only files-api + pdfs betas
        (since the large image is the only one that needed the upload path)."""
        small_img = _attachment("a.png", "image/png", b"\x89PNG" + b"x" * 100)
        big_img = _attachment(
            "b.png", "image/png",
            b"\x89PNG" + b"x" * (INLINE_BASE64_LIMIT + 50),
        )
        small_pdf = _attachment("c.pdf", "application/pdf", b"%PDF" + b"x" * 100)
        client = _mock_client_with_upload(file_id="file_B")
        content, betas = await build_content_with_attachments(
            "compare", [small_img, big_img, small_pdf], anthropic_client=client,
        )
        # Exactly one upload — the large image.
        assert client.beta.files.upload.await_count == 1
        # Three attachment blocks + one trailing text block.
        attachment_blocks = [b for b in content if b["type"] != "text" or b.get("text") != "compare"]
        # Filter precisely: image, image, document.
        types = [b["type"] for b in content if b["type"] in ("image", "document")]
        assert types == ["image", "image", "document"]
        assert set(betas) == {FILES_API_BETA, PDFS_BETA}

    async def test_image_under_5mb_raw_but_over_5mb_base64_uploads(self):
        """REGRESSION: production hit — a 4.3 MB JPEG (decoded) inflates to
        ~5.7 MB once base64-encoded, which exceeds Anthropic's inline cap.
        The cap applies to the base64 payload Anthropic receives, NOT the
        raw decoded bytes. A check on `len(raw)` would say "fine, inline it"
        and Anthropic would 400. The check must compare `len(data)`.

        Concrete numbers from the failing production request:
          raw bytes:      4,316,489  (under  5 MB → would inline if we checked raw)
          base64 chars:   5,755,320  (over   5 MB → MUST upload via Files API)
        """
        # Build raw bytes whose base64 form lands in the "raw under, base64 over" gap.
        # 4_000_000 raw bytes encodes to ~5_333_336 base64 chars — squarely in the gap.
        raw = b"\x89PNG\r\n\x1a\n" + b"A" * 4_000_000
        att = _attachment("border.jpg", "image/jpeg", raw)
        assert len(raw) < INLINE_BASE64_LIMIT, "raw must be < 5 MB to set up the trap"
        assert len(att["data"]) > INLINE_BASE64_LIMIT, "base64 must exceed Anthropic's cap"

        client = _mock_client_with_upload(file_id="file_BORDER")
        content, betas = await build_content_with_attachments(
            "border-case", [att], anthropic_client=client,
        )
        # If the check still compared raw bytes, no upload would happen.
        client.beta.files.upload.assert_awaited_once()
        assert content[0]["source"] == {"type": "file", "file_id": "file_BORDER"}
        assert FILES_API_BETA in betas

    async def test_empty_text_with_attachment_does_not_add_empty_text_block(self):
        """Anthropic rejects empty text blocks. The parser must NOT append one
        when the user dropped a file with no prompt."""
        raw = b"\x89PNG" + b"x" * 100
        content, _ = await build_content_with_attachments(
            "", [_attachment("a.png", "image/png", raw)],
        )
        text_blocks = [b for b in content if b["type"] == "text"]
        # No empty trailing text block, AND no fallback prompt either (since the
        # image block already populated content).
        assert text_blocks == []
