"""Shared local/remote-dashboard paper preparation and download endpoints."""

from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse

from edge_node.layout import Template
from edge_node.paper_models import PaperCreate, PaperExport, paper_template
from edge_node.paper_render import paper_pdf, render_paper
from edge_node.student_models import StudentError

paper_router = APIRouter()
HEADERS = {"Cache-Control": "no-store"}


@paper_router.get("/papers/local")
def papers(request: Request) -> dict:
    store = request.app.state.store
    with store.connection() as db:
        rows = db.execute(
            "SELECT id,title,created_at FROM local_exams "
            "WHERE template_id='a4-packet-v1' ORDER BY created_at DESC LIMIT 100"
        ).fetchall()
    return {"items": [dict(row) for row in rows]}


@paper_router.get("/exam-papers")
def workspace() -> FileResponse:
    return FileResponse(
        Path(__file__).parent / "static" / "exam-papers.html", headers=HEADERS
    )


@paper_router.get("/assets/exam-papers.js")
def scripts() -> FileResponse:
    return FileResponse(
        Path(__file__).parent / "static" / "exam-papers.js", headers=HEADERS
    )


@paper_router.post("/papers/local", status_code=201)
def create_paper(request: Request, body: PaperCreate) -> dict:
    template, key = paper_template(body)
    # Validate printable text before creating an immutable saved exam.
    fixture = {"id": "0" * 32, "name": "Layout validation", "student_code": "TEST"}
    for page in range(1, template.page_count + 1):
        render_paper(template, "0" * 32, fixture, "0" * 32, page)
    return request.app.state.store.create_exam(template, key, body.title)


@paper_router.post("/papers/local/{exam_id}/pdf")
def export_paper(request: Request, exam_id: str, body: PaperExport) -> Response:
    store = request.app.state.store
    exam = store.get_exam(exam_id)
    if exam is None:
        raise HTTPException(404, "Saved exam does not exist")
    template = Template.model_validate(exam["template"])
    if not template.packet:
        raise StudentError("Prepare an exam paper before exporting its PDF")
    if len(body.student_refs) * template.page_count > 50:
        raise StudentError("Download at most 50 pages per batch; select fewer students")
    students = [store.student(ref, active=True) for ref in body.student_refs]

    def pages():
        for student in students:
            attempt = uuid4().hex
            for page in range(1, template.page_count + 1):
                yield render_paper(template, exam_id, student, attempt, page)

    pdf = paper_pdf(pages())
    storage_path = store.save_pdf_export(exam_id, pdf)
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            **HEADERS,
            "Content-Disposition": f'attachment; filename="exam-{exam_id[:12]}.pdf"',
            "X-Paper-Pages": str(len(students) * template.page_count),
            "X-Storage-Path": storage_path,
        },
    )


@paper_router.get("/papers/local/attempts")
def attempts(request: Request, exam_id: str | None = Query(default=None)) -> dict:
    return {"items": request.app.state.store.paper_attempts(exam_id)}


@paper_router.get("/papers/local/attempts/{attempt_id}/pages/{page}/images/{name}")
def page_image(request: Request, attempt_id: str, page: int, name: str) -> Response:
    data = request.app.state.store.paper_image(attempt_id, page, name)
    if data is None:
        raise HTTPException(404, "Stored page image does not exist")
    return Response(data, media_type="image/jpeg", headers=HEADERS)
