from __future__ import annotations

from pathlib import Path
from typing import List, Tuple

try:
    from reportlab.lib.pagesizes import LETTER
    from reportlab.lib.units import inch
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, KeepInFrame

    HAS_REPORTLAB = True
except Exception:
    HAS_REPORTLAB = False


OUTPUT_PATH = Path("output/pdf/hirewise-ai-summary.pdf")


if HAS_REPORTLAB:
    def _bullet(text: str, style: ParagraphStyle) -> Paragraph:
        return Paragraph(text, style, bulletText="-")


def _content_sections() -> List[dict]:
    return [
        {
            "heading": "What it is",
            "paragraphs": [
                "HireWise-AI is an MVP, multi-agent recruitment screening system that improves "
                "resume screening and candidate-job matching with explainable, fairness-aware "
                "decisions. It provides a transparent pipeline from job descriptions and resumes "
                "to an accept/reject/escalate recommendation."
            ],
            "bullets": [],
        },
        {
            "heading": "Who it is for",
            "paragraphs": [
                "Recruiters and hiring teams making early-stage candidate screening decisions."
            ],
            "bullets": [],
        },
        {
            "heading": "What it does",
            "paragraphs": [],
            "bullets": [
                "Extracts structured job requirements (mandatory and preferred skills, experience level) "
                "from job descriptions.",
                "Builds candidate profiles from resumes with extracted skills, experience summaries, "
                "and proficiency hints.",
                "Computes match scores and matched-skill evidence with a reasoning trace.",
                "Runs fairness checks for protected-criteria indicators and bias heuristics.",
                "Generates human-readable explanations and key points for each decision.",
                "Issues ACCEPT/REJECT/ESCALATE recommendations and logs audit traces to SQLite.",
            ],
        },
        {
            "heading": "How it works",
            "paragraphs": [],
            "bullets": [
                "Client calls Orchestrator FastAPI /api/match with job_description and resume (MatchingRequest).",
                "Orchestrator invokes six HTTP microservices: job-requirement, resume-analysis, matching, "
                "fairness, explanation, escalation (default ports 8001-8006; Docker Compose wiring).",
                "Services share Pydantic schemas for StructuredJobRequirements, CandidateProfile, "
                "MatchingResponse, FairnessAudit, Explanation, and EscalationDecision.",
                "Orchestrator aggregates outputs into ScreeningResult, stores an audit trace in "
                "orchestrator.db, and returns the result.",
            ],
        },
        {
            "heading": "How to run",
            "paragraphs": [],
            "bullets": [
                "python -m venv venv and source venv/bin/activate",
                "pip install -r requirements.txt",
                "cp .env.example .env (edit as needed)",
                "docker compose -f infra/docker-compose.yml up --build",
                "API available at http://localhost:8000 (docs at /docs)",
            ],
        },
    ]


def _escape_pdf_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap_text(text: str, max_chars: int) -> List[str]:
    words = text.split()
    if not words:
        return [""]
    lines: List[str] = []
    current = words[0]
    for word in words[1:]:
        if len(current) + 1 + len(word) <= max_chars:
            current += f" {word}"
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def _max_chars(width: float, font_size: float, bold: bool = False) -> int:
    factor = 0.56 if bold else 0.52
    return max(20, int(width / (font_size * factor)))


def _layout_lines(body_size: float) -> Tuple[List[Tuple[str, str, float, float, float]], float]:
    page_width, page_height = 612.0, 792.0
    margin_left = 0.7 * 72.0
    margin_right = 0.7 * 72.0
    margin_top = 0.6 * 72.0
    margin_bottom = 0.6 * 72.0
    available_width = page_width - margin_left - margin_right
    available_height = page_height - margin_top - margin_bottom

    heading_size = body_size + 1.0
    title_size = body_size + 8.0
    body_leading = body_size * 1.2
    heading_leading = heading_size * 1.2
    title_leading = title_size * 1.2

    space_after_title = body_size * 0.6
    space_before_heading = body_size * 0.6
    space_after_heading = body_size * 0.2
    space_after_paragraph = body_size * 0.3
    space_after_section = body_size * 0.4
    bullet_indent = body_size + 2.0

    lines: List[Tuple[str, str, float, float, float]] = []

    y = page_height - margin_top

    def add_lines(text_lines: List[str], font: str, size: float, x: float, leading: float) -> None:
        nonlocal y
        for line in text_lines:
            y -= leading
            lines.append((line, font, size, x, y))

    title_lines = _wrap_text("HireWise-AI Summary", _max_chars(available_width, title_size, bold=True))
    add_lines(title_lines, "F2", title_size, margin_left, title_leading)
    y -= space_after_title

    sections = _content_sections()
    for index, section in enumerate(sections):
        if index > 0:
            y -= space_before_heading

        heading_lines = _wrap_text(
            section["heading"],
            _max_chars(available_width, heading_size, bold=True),
        )
        add_lines(heading_lines, "F2", heading_size, margin_left, heading_leading)
        y -= space_after_heading

        for paragraph in section["paragraphs"]:
            paragraph_lines = _wrap_text(paragraph, _max_chars(available_width, body_size))
            add_lines(paragraph_lines, "F1", body_size, margin_left, body_leading)
            y -= space_after_paragraph

        for bullet in section["bullets"]:
            bullet_width = available_width - bullet_indent
            bullet_lines = _wrap_text(bullet, _max_chars(bullet_width, body_size))
            if bullet_lines:
                bullet_lines[0] = f"- {bullet_lines[0]}"
                for i in range(1, len(bullet_lines)):
                    bullet_lines[i] = f"  {bullet_lines[i]}"
            add_lines(bullet_lines, "F1", body_size, margin_left + bullet_indent, body_leading)

        y -= space_after_section

    used_height = (page_height - margin_top) - y
    return lines, used_height - available_height


def _write_manual_pdf(path: Path) -> None:
    body_size = 10.0
    min_body_size = 8.0
    overflow = 1.0
    lines: List[Tuple[str, str, float, float, float]] = []

    while body_size >= min_body_size and overflow > 0:
        lines, overflow = _layout_lines(body_size)
        if overflow > 0:
            body_size -= 0.5

    if overflow > 0:
        raise RuntimeError("Unable to fit content on one page with manual PDF generator.")

    content_lines: List[str] = ["BT"]
    for text, font, size, x, y in lines:
        safe_text = _escape_pdf_text(text)
        content_lines.append(f"/{font} {size:.2f} Tf")
        content_lines.append(f"1 0 0 1 {x:.2f} {y:.2f} Tm")
        content_lines.append(f"({safe_text}) Tj")
    content_lines.append("ET")
    stream = "\n".join(content_lines)
    stream_bytes = stream.encode("ascii")

    objects: List[bytes] = []
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")
    objects.append(b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n")
    objects.append(
        b"3 0 obj\n"
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]\n"
        b"   /Resources << /Font << /F1 4 0 R /F2 5 0 R >> >>\n"
        b"   /Contents 6 0 R >>\n"
        b"endobj\n"
    )
    objects.append(b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n")
    objects.append(b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>\nendobj\n")
    objects.append(
        b"6 0 obj\n"
        + f"<< /Length {len(stream_bytes)} >>\n".encode("ascii")
        + b"stream\n"
        + stream_bytes
        + b"\nendstream\nendobj\n"
    )

    pdf = bytearray()
    pdf.extend(b"%PDF-1.4\n")

    offsets = [0]
    for obj in objects:
        offsets.append(len(pdf))
        pdf.extend(obj)

    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))

    pdf.extend(b"trailer\n")
    pdf.extend(f"<< /Size {len(offsets)} /Root 1 0 R >>\n".encode("ascii"))
    pdf.extend(b"startxref\n")
    pdf.extend(f"{xref_offset}\n".encode("ascii"))
    pdf.extend(b"%%EOF\n")

    path.write_bytes(pdf)


def _build_story() -> list:
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "Title",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=18,
        leading=22,
        spaceAfter=6,
    )

    heading_style = ParagraphStyle(
        "Heading",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=14,
        spaceBefore=6,
        spaceAfter=2,
    )

    body_style = ParagraphStyle(
        "Body",
        parent=styles["BodyText"],
        fontName="Helvetica",
        fontSize=9.5,
        leading=12,
        spaceAfter=2,
    )

    bullet_style = ParagraphStyle(
        "Bullet",
        parent=body_style,
        leftIndent=12,
        bulletIndent=0,
        spaceAfter=1,
    )

    story: list = []

    story.append(Paragraph("HireWise-AI Summary", title_style))

    for section in _content_sections():
        story.append(Paragraph(section["heading"], heading_style))
        for paragraph in section["paragraphs"]:
            story.append(Paragraph(paragraph, body_style))
        for bullet in section["bullets"]:
            story.append(_bullet(bullet, bullet_style))

    return story


def _write_reportlab_pdf() -> None:
    doc = SimpleDocTemplate(
        str(OUTPUT_PATH),
        pagesize=LETTER,
        leftMargin=0.7 * inch,
        rightMargin=0.7 * inch,
        topMargin=0.6 * inch,
        bottomMargin=0.6 * inch,
        title="HireWise-AI Summary",
        author="HireWise-AI",
    )

    frame_width = doc.pagesize[0] - doc.leftMargin - doc.rightMargin
    frame_height = doc.pagesize[1] - doc.topMargin - doc.bottomMargin

    story = _build_story()
    content = KeepInFrame(frame_width, frame_height, story, mode="shrink")
    doc.build([content])


def main() -> None:
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    if HAS_REPORTLAB:
        _write_reportlab_pdf()
    else:
        _write_manual_pdf(OUTPUT_PATH)


if __name__ == "__main__":
    main()
