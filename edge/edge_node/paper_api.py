"""Shared local/remote-dashboard paper preparation and download endpoints."""

from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse

from edge_node.heavy import WrittenReference
from edge_node.layout import CreateExamRequest, Template
from edge_node.paper_models import (
    PaperCreate,
    PaperExport,
    PaperKeyChange,
    paper_template,
)
from edge_node.paper_render import paper_pdf, render_paper
from edge_node.student_models import StudentError

paper_router = APIRouter()
HEADERS = {"Cache-Control": "no-store"}


@paper_router.get("/papers/local")
def papers(request: Request) -> dict:
    store = request.app.state.store
    with store.connection() as db:
        rows = db.execute(
            "SELECT * FROM local_exams e WHERE template_id='a4-packet-v1' "
            "AND NOT EXISTS(SELECT 1 FROM local_exams n "
            "WHERE n.assessment_ref=e.assessment_ref "
            "AND n.template_id=e.template_id AND n.version_number>e.version_number) "
            "ORDER BY created_at DESC LIMIT 100"
        ).fetchall()
    return {"items": [store._exam(row) for row in rows]}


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


@paper_router.get("/assets/paper-editor.js")
def paper_editor() -> FileResponse:
    return FileResponse(
        Path(__file__).parent / "static" / "paper-editor.js", headers=HEADERS
    )


@paper_router.post("/papers/local", status_code=201)
def create_paper(request: Request, body: PaperCreate) -> dict:
    template, key = paper_template(body)
    # Validate printable text before creating an immutable saved exam.
    fixture = {"id": "0" * 32, "name": "Layout validation", "student_code": "TEST"}
    for page in range(1, template.page_count + 1):
        render_paper(template, "0" * 32, fixture, "0" * 32, page)
    options = CreateExamRequest(
        title=body.title,
        template_id="a4-student-v1",
        answer_key=key,
        subject_ref=body.subject_ref,
        due_at=body.due_at,
    )
    refs = {
        crop.id: WrittenReference(
            model_answer=q.model_answer.strip(), criteria=q.criteria
        ).model_dump()
        for crop, q in zip(template.crops, body.written_questions, strict=True)
        if q.model_answer
    }
    return request.app.state.store.create_exam(
        template, key, body.title, options, written_refs=refs
    )


@paper_router.post("/papers/local/{exam_id}/answer-key", status_code=201)
def change_key(request: Request, exam_id: str, body: PaperKeyChange) -> dict:
    return request.app.state.store.change_paper_key(
        exam_id, body.answer_key, body.reason
    )


@paper_router.post("/papers/local/{exam_id}/pdf")
def export_paper(request: Request, exam_id: str, body: PaperExport) -> Response:
    store = request.app.state.store
    exam = store.get_exam(exam_id)
    if exam is None:
        raise HTTPException(404, "Saved exam does not exist")
    template = Template.model_validate(exam["template"])
    if not template.packet:
        raise StudentError("Prepare an exam paper before exporting its PDF")
    with store.connection() as db:
        store.require_current_paper(db, exam)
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
