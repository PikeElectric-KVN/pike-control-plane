"""The app-export container format — the only module that knows the layout.

A v1.1 export is a ZIP:

    pike-app-{slug}-{id8}.zip
    ├── manifest.json               ← ZIP_STORED, written FIRST
    ├── records/{table_eid}.jsonl   ← one JSON object per line, one file/table
    ├── kb_text/{doc_eid}.txt       ← a KB document's extracted plain text
    ├── kb_chunks/{doc_eid}.jsonl   ← its embedded passages, one per line
    └── attachments/{attachment_eid}/{filename}

The two `kb_*` directories exist for the same reason `records/` does: the
manifest is POSTed whole to build an import plan, and a single KB document's
`raw_text` runs to 2 MB with a 1536-float vector behind every chunk of it.

`manifest.json` is the whole-app metadata bundle with `pike_export_version`
`"1.1"` and WITHOUT `tables[i].records` — those moved into `records/`. Writing
it first and uncompressed is what lets the browser read it out of a local file
by slicing the first few KB, with no zip library and no upload (see
`frontend/src/lib/zipManifest.ts`).

A v1.0 export was a bare `.json` with records inlined. `open_bundle` accepts
both — it sniffs the ZIP magic rather than trusting the file extension — and
presents one interface to the import code, so the legacy path needs no special
casing anywhere else.
"""
from __future__ import annotations

import json
import zipfile
from dataclasses import dataclass, field
from tempfile import SpooledTemporaryFile
from typing import IO, Iterator

from app.core.logger import get_logger

logger = get_logger(__name__)

#: The first four bytes of every ZIP local file header.
ZIP_MAGIC = b"PK\x03\x04"

MANIFEST_NAME = "manifest.json"
RECORDS_DIR = "records"
ATTACHMENTS_DIR = "attachments"
KB_TEXT_DIR = "kb_text"
KB_CHUNKS_DIR = "kb_chunks"

#: Beyond this, the temporary file spills from memory to disk. An export holds
#: at most one chunk plus this in RAM.
SPOOL_MAX_BYTES = 32 * 1024 * 1024


def records_entry(table_eid: str) -> str:
    return f"{RECORDS_DIR}/{table_eid}.jsonl"


def kb_text_entry(doc_eid: str) -> str:
    return f"{KB_TEXT_DIR}/{doc_eid}.txt"


def kb_chunks_entry(doc_eid: str) -> str:
    return f"{KB_CHUNKS_DIR}/{doc_eid}.jsonl"


def attachment_entry(attachment_eid: str, filename: str) -> str:
    # The filename is only a label inside the zip — the manifest is the source
    # of truth. Strip path separators so a crafted filename cannot escape.
    safe = (filename or "file").replace("\\", "_").replace("/", "_").lstrip(".")
    return f"{ATTACHMENTS_DIR}/{attachment_eid}/{safe or 'file'}"


# ── Reading ───────────────────────────────────────────────────────────────────


@dataclass
class Bundle:
    """An opened export, whatever container it arrived in.

    `manifest` is the metadata dict the import code consumes. `records_for` and
    `attachment_bytes` are the two things that are NOT in it, because they can
    be arbitrarily large and are read on demand.
    """

    manifest: dict
    _zip: zipfile.ZipFile | None = None
    #: Only populated for v1.0, where records were inlined in the manifest.
    _inline_records: dict[str, list[dict]] = field(default_factory=dict)

    @property
    def version(self) -> str:
        return self.manifest.get("pike_export_version") or ""

    @property
    def attachments(self) -> list[dict]:
        return self.manifest.get("attachments") or []

    def records_for(self, table_eid: str) -> list[dict]:
        """Every row for one table. v1.0 reads them from memory; v1.1 parses
        one `.jsonl` entry. Either way the caller gets a plain list."""
        if self._zip is None:
            return self._inline_records.get(table_eid, [])
        name = records_entry(table_eid)
        try:
            raw = self._zip.read(name)
        except KeyError:
            return []
        out: list[dict] = []
        for line in raw.splitlines():
            line = line.strip()
            if line:
                out.append(json.loads(line))
        return out

    def kb_text_for(self, doc_eid: str) -> str | None:
        """One KB document's extracted text, or None if it did not travel
        (a 1.x bundle, or a document that had no `raw_text` to export)."""
        if self._zip is None:
            return None
        try:
            return self._zip.read(kb_text_entry(doc_eid)).decode("utf-8")
        except KeyError:
            return None

    def kb_chunks_for(self, doc_eid: str) -> list[dict]:
        """One KB document's embedded passages. Empty when the export was taken
        without embeddings, which is the default — the importer then rebuilds
        them from `kb_text_for` instead."""
        if self._zip is None:
            return []
        try:
            raw = self._zip.read(kb_chunks_entry(doc_eid))
        except KeyError:
            return []
        return [json.loads(line) for line in raw.splitlines() if line.strip()]

    def attachment_bytes(self, attachment_eid: str, filename: str) -> bytes | None:
        """The file behind one manifest attachment entry, or None if the
        bundle does not carry it (exported with attachments off, or truncated)."""
        if self._zip is None:
            return None
        try:
            return self._zip.read(attachment_entry(attachment_eid, filename))
        except KeyError:
            return None

    def as_import_bundle(self) -> dict:
        """The dict the import code takes. Records are attached as a LOADER
        rather than being materialised, so a hundred-thousand-row table is only
        ever in memory for the one INSERT pass that consumes it."""
        bundle = dict(self.manifest)
        bundle["_records_loader"] = self.records_for
        bundle["_attachment_loader"] = self.attachment_bytes
        bundle["_kb_text_loader"] = self.kb_text_for
        bundle["_kb_chunks_loader"] = self.kb_chunks_for
        return bundle

    def close(self) -> None:
        if self._zip is not None:
            self._zip.close()

    def __enter__(self) -> "Bundle":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def open_bundle(content: bytes | IO[bytes]) -> Bundle:
    """Open an uploaded export. Accepts a v1.1 zip or a v1.0 `.json`.

    Detection is by content, not by file extension — a user who renames the
    download still gets the right reader, and a `.zip` that is really JSON is
    not mistaken for a corrupt archive.
    """
    if isinstance(content, bytes):
        head = content[:4]
        stream: IO[bytes] | None = None
    else:
        pos = content.tell()
        head = content.read(4)
        content.seek(pos)
        stream = content

    if head == ZIP_MAGIC:
        zf = zipfile.ZipFile(stream if stream is not None else _as_stream(content))
        try:
            manifest = json.loads(zf.read(MANIFEST_NAME))
        except KeyError:
            zf.close()
            raise ValueError(
                "This archive is not a Pike app export — it has no manifest.json."
            )
        except json.JSONDecodeError:
            zf.close()
            raise ValueError("The export's manifest.json is not valid JSON.")
        return Bundle(manifest=manifest, _zip=zf)

    raw = content if isinstance(content, bytes) else content.read()
    try:
        manifest = json.loads(raw)
    except json.JSONDecodeError:
        raise ValueError("Invalid file: expected a Pike app export (.zip or .json).")
    if not isinstance(manifest, dict):
        raise ValueError("Invalid file: expected a Pike app export (.zip or .json).")

    # v1.0 inlined records under tables[i].records. Lift them out so the rest
    # of the code reads records through exactly one path.
    inline: dict[str, list[dict]] = {}
    for tbl in manifest.get("tables") or []:
        rows = tbl.get("records")
        if rows:
            inline[tbl.get("_eid")] = rows
    return Bundle(manifest=manifest, _inline_records=inline)


def _as_stream(data: bytes) -> IO[bytes]:
    import io

    return io.BytesIO(data)


# ── Writing ───────────────────────────────────────────────────────────────────


class BundleWriter:
    """Builds a v1.1 zip into a spooled temp file.

    Entry order matters: `manifest.json` goes first and uncompressed so a
    client can read it from the head of the file. Everything after it is
    deflated — record JSONL compresses very well, and already-compressed
    attachment bytes cost little to try.
    """

    def __init__(self) -> None:
        self._file: SpooledTemporaryFile = SpooledTemporaryFile(max_size=SPOOL_MAX_BYTES)
        self._zip = zipfile.ZipFile(self._file, "w", zipfile.ZIP_DEFLATED)
        self._manifest_written = False

    def write_manifest(self, manifest: dict) -> None:
        if self._manifest_written:
            raise RuntimeError("manifest already written")
        self._zip.writestr(
            MANIFEST_NAME,
            json.dumps(manifest, indent=2, default=str),
            compress_type=zipfile.ZIP_STORED,
        )
        self._manifest_written = True

    def open_records(self, table_eid: str):
        """A writable handle for one table's `.jsonl`, so rows can be streamed
        in as they come off the cursor instead of accumulated."""
        if not self._manifest_written:
            raise RuntimeError("write_manifest() must come first")
        return self._zip.open(records_entry(table_eid), "w")

    def write_kb_text(self, doc_eid: str, text: str) -> None:
        self._zip.writestr(kb_text_entry(doc_eid), text)

    def open_kb_chunks(self, doc_eid: str):
        """A writable handle for one document's chunk `.jsonl`, so vectors can
        be streamed off the cursor rather than held — a 10k-chunk KB is ~200 MB
        of float text and must never be assembled in memory first."""
        if not self._manifest_written:
            raise RuntimeError("write_manifest() must come first")
        return self._zip.open(kb_chunks_entry(doc_eid), "w")

    def write_attachment(self, attachment_eid: str, filename: str, data: bytes) -> None:
        self._zip.writestr(attachment_entry(attachment_eid, filename), data)

    def finish(self) -> SpooledTemporaryFile:
        """Close the archive and hand back the file, positioned at the start."""
        self._zip.close()
        self._file.seek(0)
        return self._file

    def abort(self) -> None:
        """Discard a half-built bundle.

        An export that raises partway (no storage backend, a blob that will not
        download) would otherwise leave the temp file to the garbage collector,
        and `ZipFile.__del__` then tries to write a central directory into a
        file that has already been closed. Order matters: the zip first, so it
        stops holding the handle, then the file itself.
        """
        try:
            self._zip.close()
        except Exception:  # pragma: no cover - the archive is being thrown away
            pass
        self._file.close()


def iter_file(fh: IO[bytes], chunk_size: int = 64 * 1024) -> Iterator[bytes]:
    """Stream a finished bundle to the client, then release the temp file."""
    try:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                return
            yield chunk
    finally:
        fh.close()
