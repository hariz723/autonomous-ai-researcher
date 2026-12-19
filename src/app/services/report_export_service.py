"""Report retrieval and multi-format export service (Markdown, JSON, PDF, DOCX)."""

import json
import re
import uuid
from dataclasses import dataclass
from html import escape
from io import BytesIO
from typing import Any

import pymupdf
from docx import Document as DocxDocument
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import ForbiddenError, NotFoundError
from app.db.models.quality import ResearchReport
from app.db.repositories.quality_repo import QualityRepository
from app.schemas.report import ReportExportFormat, ResearchReportResponse
from app.schemas.run import CitationSummary

_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class ExportedReportFile:
    """Serialized downloadable report artifact."""

    content: bytes
    media_type: str
    filename: str


def _safe_filename(title: str, version: int, ext: str) -> str:
    slug = _SLUG_RE.sub("_", title.strip()).strip("._")[:80] or "research_report"
    return f"{slug}_v{version}.{ext}"


def _render_pdf_bytes(report: ResearchReport, *, watermark: str | None) -> bytes:
    """Render structured/Markdown report cleanly to multi-page A4 PDF via pymupdf.Story."""
    payload = report.structured_payload or {}
    sections = payload.get("sections") or []
    limitations = payload.get("limitations") or []
    citations = payload.get("citations") or []

    html_parts: list[str] = [
        "<html><head><style>",
        "body { font-family: sans-serif; font-size: 10.5pt; line-height: 1.45; color: #111827; }",
        "h1 { font-size: 18pt; margin-bottom: 6pt; color: #0f172a; }",
        "h2 { font-size: 13pt; margin-top: 14pt; margin-bottom: 4pt; color: #1e293b; }",
        "p { margin-bottom: 8pt; }",
        ".watermark { background: #fef3c7; color: #92400e; padding: 6pt; "
        "font-weight: bold; margin-bottom: 10pt; border: 1px solid #f59e0b; }",
        "li { margin-bottom: 4pt; }",
        "</style></head><body>",
    ]
    if watermark:
        html_parts.append(f'<div class="watermark">{escape(watermark)}</div>')
    html_parts.append(f"<h1>{escape(report.title)}</h1>")
    html_parts.append(
        f"<p><em>Version {report.report_version} | "
        f"Status: {escape(report.approval_status)}</em></p>"
    )
    html_parts.append("<h2>Executive Summary</h2>")
    html_parts.append(f"<p>{escape(report.executive_summary)}</p>")

    methodology = str(payload.get("methodology", "")).strip()
    if methodology:
        html_parts.append("<h2>Methodology</h2>")
        html_parts.append(f"<p>{escape(methodology)}</p>")

    if isinstance(sections, list):
        for sec in sections:
            if not isinstance(sec, dict):
                continue
            sec_title = escape(str(sec.get("title", "Section")))
            sec_body = escape(str(sec.get("markdown_body", ""))).replace("\n", "<br/>")
            html_parts.append(f"<h2>{sec_title}</h2><p>{sec_body}</p>")

    if isinstance(limitations, list) and limitations:
        html_parts.append("<h2>Limitations</h2><ul>")
        for lim in limitations:
            html_parts.append(f"<li>{escape(str(lim))}</li>")
        html_parts.append("</ul>")

    if isinstance(citations, list) and citations:
        html_parts.append("<h2>References</h2><ul>")
        for cit in citations:
            if not isinstance(cit, dict):
                continue
            cid = escape(str(cit.get("citation_id", "")))
            ctitle = escape(str(cit.get("title", "")))
            cref = escape(str(cit.get("source_ref", "")))
            html_parts.append(f"<li><strong>[{cid}]</strong> {ctitle} — {cref}</li>")
        html_parts.append("</ul>")

    html_parts.append("</body></html>")
    html_doc = "".join(html_parts)

    buf = BytesIO()
    story = pymupdf.Story(html=html_doc)  # type: ignore[no-untyped-call]
    writer = pymupdf.DocumentWriter(buf)  # type: ignore[no-untyped-call]
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (42, 42, -42, -42)
    more = True
    while more:
        dev = writer.begin_page(mediabox)  # type: ignore[no-untyped-call]
        more, _ = story.place(where)  # type: ignore[no-untyped-call]
        story.draw(dev, None)  # type: ignore[no-untyped-call]
        writer.end_page()  # type: ignore[no-untyped-call]
    writer.close()  # type: ignore[no-untyped-call]
    return buf.getvalue()


def _render_docx_bytes(report: ResearchReport, *, watermark: str | None) -> bytes:
    """Render structured report cleanly to Word DOCX via python-docx."""
    doc = DocxDocument()
    if watermark:
        banner = doc.add_paragraph()
        run = banner.add_run(f"[{watermark}]")
        run.bold = True

    doc.add_heading(report.title, level=0)
    doc.add_paragraph(
        f"Version {report.report_version} | Approval Status: {report.approval_status}"
    )

    doc.add_heading("Executive Summary", level=1)
    doc.add_paragraph(report.executive_summary)

    payload = report.structured_payload or {}
    methodology = str(payload.get("methodology", "")).strip()
    if methodology:
        doc.add_heading("Methodology", level=1)
        doc.add_paragraph(methodology)

    for sec in payload.get("sections") or []:
        if not isinstance(sec, dict):
            continue
        doc.add_heading(str(sec.get("title", "Section")), level=1)
        doc.add_paragraph(str(sec.get("markdown_body", "")))

    limitations = payload.get("limitations") or []
    if limitations:
        doc.add_heading("Limitations", level=1)
        for lim in limitations:
            doc.add_paragraph(str(lim), style="List Bullet")

    citations = payload.get("citations") or []
    if citations:
        doc.add_heading("References", level=1)
        for cit in citations:
            if not isinstance(cit, dict):
                continue
            cid = cit.get("citation_id", "")
            ctitle = cit.get("title", "")
            cref = cit.get("source_ref", "")
            doc.add_paragraph(f"[{cid}] {ctitle} — {cref}", style="List Bullet")

    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


class ReportExportService:
    """Handles report retrieval, export approval gates, watermarking, and serialization."""

    def __init__(self, *, db_session: AsyncSession, settings: Settings) -> None:
        self._db = db_session
        self._settings = settings
        self._repo = QualityRepository(db_session)

    async def get_report(
        self,
        *,
        report_id: uuid.UUID,
        workspace_id: uuid.UUID,
    ) -> ResearchReportResponse:
        row = await self._repo.get_report(report_id, workspace_id=workspace_id)
        if row is None:
            raise NotFoundError("Research report not found in workspace.")
        citations = await self._repo.list_session_citations(row.session_id)
        return ResearchReportResponse(
            id=row.id,
            session_id=row.session_id,
            workspace_id=row.workspace_id,
            report_version=row.report_version,
            title=row.title,
            executive_summary=row.executive_summary,
            structured_payload=row.structured_payload,
            markdown_content=row.markdown_content,
            citations=[CitationSummary.model_validate(c) for c in citations],
            approval_status=row.approval_status,
            version=row.version,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def export_report(
        self,
        *,
        report_id: uuid.UUID,
        workspace_id: uuid.UUID,
        fmt: ReportExportFormat,
        require_approval_for_export: bool | None = None,
    ) -> ExportedReportFile:
        row = await self._repo.get_report(report_id, workspace_id=workspace_id)
        if row is None:
            raise NotFoundError("Research report not found in workspace.")

        if row.approval_status == "rejected":
            raise ForbiddenError("Rejected reports cannot be exported.")

        require_approval = (
            require_approval_for_export
            if require_approval_for_export is not None
            else self._settings.require_approval_for_export
        )
        if row.approval_status != "approved" and require_approval:
            raise ForbiddenError(
                "Unapproved reports cannot be exported while REQUIRE_APPROVAL_FOR_EXPORT=true."
            )

        watermark = (
            "DRAFT — UNAPPROVED REPORT" if row.approval_status != "approved" else None
        )

        if fmt == "markdown":
            prefix = f"> **{watermark}**\n\n" if watermark else ""
            content = (prefix + row.markdown_content).encode("utf-8")
            return ExportedReportFile(
                content=content,
                media_type="text/markdown; charset=utf-8",
                filename=_safe_filename(row.title, row.report_version, "md"),
            )

        if fmt == "json":
            export_obj: dict[str, Any] = {
                "report_id": str(row.id),
                "session_id": str(row.session_id),
                "report_version": row.report_version,
                "approval_status": row.approval_status,
                "watermark": watermark,
                "title": row.title,
                "executive_summary": row.executive_summary,
                "structured_payload": row.structured_payload,
            }
            return ExportedReportFile(
                content=json.dumps(export_obj, indent=2).encode("utf-8"),
                media_type="application/json",
                filename=_safe_filename(row.title, row.report_version, "json"),
            )

        if fmt == "pdf":
            return ExportedReportFile(
                content=_render_pdf_bytes(row, watermark=watermark),
                media_type="application/pdf",
                filename=_safe_filename(row.title, row.report_version, "pdf"),
            )

        return ExportedReportFile(
            content=_render_docx_bytes(row, watermark=watermark),
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            filename=_safe_filename(row.title, row.report_version, "docx"),
        )
