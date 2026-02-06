"""Tests for resume parsing utilities."""
from io import BytesIO

import pytest
from starlette.datastructures import UploadFile
from starlette.datastructures import Headers

from services.orchestrator import resume_parser


def _make_upload(filename: str, data: bytes, content_type: str = "application/pdf") -> UploadFile:
    headers = Headers({"content-type": content_type})
    return UploadFile(filename=filename, file=BytesIO(data), headers=headers)


def test_extract_text_from_pdf_dispatch(monkeypatch):
    monkeypatch.setattr(resume_parser, "_extract_text_from_pdf", lambda data: "pdf text")
    upload = _make_upload("resume.pdf", b"%PDF-1.4 data", "application/pdf")
    text = resume_parser.extract_text_from_upload(upload)
    assert text == "pdf text"


def test_extract_text_from_docx_dispatch(monkeypatch):
    monkeypatch.setattr(resume_parser, "_extract_text_from_docx", lambda data: "docx text")
    upload = _make_upload(
        "resume.docx",
        b"PK\x03\x04docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    text = resume_parser.extract_text_from_upload(upload)
    assert text == "docx text"


def test_extract_text_from_doc_dispatch(monkeypatch):
    monkeypatch.setattr(resume_parser, "_extract_text_from_doc", lambda data: "doc text")
    upload = _make_upload(
        "resume.doc",
        b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1doc",
        "application/msword",
    )
    text = resume_parser.extract_text_from_upload(upload)
    assert text == "doc text"


def test_rejects_invalid_extension():
    upload = _make_upload("resume.txt", b"data", "text/plain")
    with pytest.raises(resume_parser.ResumeParseError):
        resume_parser.extract_text_from_upload(upload)


def test_rejects_invalid_mime_type():
    upload = _make_upload("resume.pdf", b"data", "text/plain")
    with pytest.raises(resume_parser.ResumeParseError):
        resume_parser.extract_text_from_upload(upload)


def test_rejects_empty_extraction(monkeypatch):
    monkeypatch.setattr(resume_parser, "_extract_text_from_pdf", lambda data: "")
    upload = _make_upload("resume.pdf", b"%PDF-1.4 data", "application/pdf")
    with pytest.raises(resume_parser.ResumeParseError):
        resume_parser.extract_text_from_upload(upload)


def test_doc_requires_antiword(monkeypatch):
    monkeypatch.delenv("ANTIWORD_PATH", raising=False)
    monkeypatch.setattr(resume_parser.shutil, "which", lambda _: None)
    upload = _make_upload(
        "resume.doc",
        b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1doc",
        "application/msword",
    )
    with pytest.raises(resume_parser.ResumeParseError):
        resume_parser.extract_text_from_upload(upload)


def test_rejects_oversized_upload(monkeypatch):
    monkeypatch.setattr(resume_parser, "MAX_UPLOAD_MB", 0)
    upload = _make_upload("resume.pdf", b"%PDF-1.4 data", "application/pdf")
    with pytest.raises(resume_parser.ResumeParseError):
        resume_parser.extract_text_from_upload(upload)


def test_rejects_magic_mismatch():
    upload = _make_upload("resume.pdf", b"not a pdf", "application/pdf")
    with pytest.raises(resume_parser.ResumeParseError):
        resume_parser.extract_text_from_upload(upload)


def test_rejects_malformed_docx_payload():
    upload = _make_upload(
        "resume.docx",
        b"PK\x03\x04not-a-real-docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    with pytest.raises(resume_parser.ResumeParseError):
        resume_parser.extract_text_from_upload(upload)


def test_validate_text_input_limits(monkeypatch):
    monkeypatch.setattr(resume_parser, "MAX_TEXT_CHARS", 5)
    with pytest.raises(resume_parser.ResumeParseError):
        resume_parser.validate_text_input("too long text")
