"""Resume parsing helpers for uploads and raw text."""
from __future__ import annotations

import os
import shutil
# antiword execution requires subprocess use for legacy .doc parsing.
import subprocess  # nosec B404
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile


import pdfplumber
from docx import Document
from fastapi import UploadFile

MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "5"))
MAX_TEXT_CHARS = int(os.getenv("MAX_TEXT_CHARS", "50000"))

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".doc"}
ALLOWED_MIME_TYPES = {
    "application/pdf",
    "application/msword",
    "application/vnd.ms-word",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/octet-stream",
}

MAGIC_PDF = b"%PDF-"
MAGIC_DOCX = b"PK"
MAGIC_DOC = b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"


class ResumeParseError(ValueError):
    """Raised when resume parsing fails."""


def _normalize_text(text: str) -> str:
    cleaned = "\n".join(line.strip() for line in text.replace("\r", "\n").split("\n"))
    cleaned = "\n".join(line for line in cleaned.split("\n") if line)
    return cleaned.strip()


def _enforce_text_limits(text: str) -> str:
    if not text or not text.strip():
        raise ResumeParseError("Resume text is empty after parsing.")
    if len(text) > MAX_TEXT_CHARS:
        raise ResumeParseError("Resume text exceeds MAX_TEXT_CHARS limit.")
    return text


def validate_text_input(text: str) -> str:
    if not text or not text.strip():
        raise ResumeParseError("Resume text is required.")
    normalized = _normalize_text(text)
    return _enforce_text_limits(normalized)


def _ensure_allowed_file(filename: str, content_type: str | None) -> str:
    extension = Path(filename).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise ResumeParseError("Unsupported file type. Allowed: PDF, DOCX, DOC.")
    if content_type and content_type not in ALLOWED_MIME_TYPES:
        raise ResumeParseError("Unsupported content type for resume upload.")
    return extension


def _extract_text_from_pdf(data: bytes) -> str:
    text_chunks: list[str] = []
    with pdfplumber.open(BytesIO(data)) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text() or ""
            text_chunks.append(page_text)
    return "\n".join(text_chunks)


def _extract_text_from_docx(data: bytes) -> str:
    document = Document(BytesIO(data))
    return "\n".join(paragraph.text for paragraph in document.paragraphs)


def _extract_text_from_doc(data: bytes) -> str:
    antiword_path = os.getenv("ANTIWORD_PATH") or shutil.which("antiword")
    if not antiword_path:
        raise ResumeParseError("antiword is required to parse .doc files.")

    with NamedTemporaryFile(delete=False, suffix=".doc") as tmp_file:
        tmp_file.write(data)
        tmp_path = tmp_file.name

    try:
        result = subprocess.run(
            # Executable path is configured locally and input file is a generated temp path.
            [antiword_path, tmp_path],  # nosec B603
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if result.returncode != 0:
            raise ResumeParseError("Failed to parse .doc resume with antiword.")
        return result.stdout
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def _check_upload_size(data: bytes) -> None:
    max_bytes = MAX_UPLOAD_MB * 1024 * 1024
    if len(data) > max_bytes:
        raise ResumeParseError("Uploaded file exceeds MAX_UPLOAD_MB limit.")


def _read_upload_data(upload: UploadFile) -> bytes:
    max_bytes = MAX_UPLOAD_MB * 1024 * 1024
    chunk_size = 1024 * 1024
    total = 0
    chunks: list[bytes] = []
    try:
        upload.file.seek(0)
        while True:
            chunk = upload.file.read(chunk_size)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ResumeParseError("Uploaded file exceeds MAX_UPLOAD_MB limit.")
            chunks.append(chunk)
    except ResumeParseError:
        raise
    except Exception as exc:
        raise ResumeParseError("Failed to read uploaded file.") from exc
    return b"".join(chunks)


def _check_magic(extension: str, data: bytes) -> None:
    if not data:
        raise ResumeParseError("Uploaded file is empty.")
    if extension == ".pdf" and not data.startswith(MAGIC_PDF):
        raise ResumeParseError("PDF signature mismatch.")
    if extension == ".docx" and not data.startswith(MAGIC_DOCX):
        raise ResumeParseError("DOCX signature mismatch.")
    if extension == ".doc" and not data.startswith(MAGIC_DOC):
        raise ResumeParseError("DOC signature mismatch.")


def extract_text_from_upload(upload: UploadFile) -> str:
    if upload is None:
        raise ResumeParseError("Resume file is required.")

    extension = _ensure_allowed_file(upload.filename or "", upload.content_type)
    data = _read_upload_data(upload)
    _check_magic(extension, data)

    try:
        if extension == ".pdf":
            extracted = _extract_text_from_pdf(data)
        elif extension == ".docx":
            extracted = _extract_text_from_docx(data)
        else:
            extracted = _extract_text_from_doc(data)
    except ResumeParseError:
        raise
    except Exception as exc:
        raise ResumeParseError(f"Failed to parse {extension} resume.") from exc

    normalized = _normalize_text(extracted)
    return _enforce_text_limits(normalized)
