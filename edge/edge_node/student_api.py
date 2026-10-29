"""HTTP student foundation. The dashboard UI and cloud sync ship separately."""

import base64
import csv
import html
import io

import cv2
from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from edge_node.layout import load_template
from edge_node.sheets import render_sheet
from edge_node.student_models import (
    AssessmentPatch,
    AssignmentRequest,
    GroupCreate,
    GroupPatch,
    ImportCommitRequest,
    ImportPreviewRequest,
    LinkStudentRequest,
    MembershipRequest,
    Ref,
    ReviewRequest,
    StudentCreate,
    StudentPatch,
    WithdrawRequest,
)

router = APIRouter()
HEADERS = {"Cache-Control": "no-store"}


def result(data: object, status: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status, headers=HEADERS)


@router.get("/students/local")
def students(
    request: Request,
    query: str = Query(default="", max_length=120),
    class_ref: Ref | None = None,
    archived: bool = False,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
) -> JSONResponse:
    return result(
        request.app.state.store.students(query, class_ref, archived, limit, offset)
    )


@router.post("/students/local", status_code=201)
def create_student(request: Request, body: StudentCreate) -> JSONResponse:
    return result(request.app.state.store.create_student(body), 201)


@router.get("/students/local/import/template")
def import_template() -> Response:
    return Response(
        "student_id,name,email\n0012,Demo Student,demo@example.org\n",
        media_type="text/csv",
        headers={
            **HEADERS,
            "Content-Disposition": 'attachment; filename="students.csv"',
        },
    )


@router.post("/students/local/import/preview")
def preview(request: Request, body: ImportPreviewRequest) -> JSONResponse:
    return result(request.app.state.store.import_preview(body))


@router.post("/students/local/import/commit")
def commit(request: Request, body: ImportCommitRequest) -> JSONResponse:
    return result(request.app.state.store.import_commit(body))


@router.get("/students/local/{student_ref}")
def student(request: Request, student_ref: Ref) -> JSONResponse:
    return result(request.app.state.store.student(student_ref))


@router.patch("/students/local/{student_ref}")
def edit_student(
    request: Request, student_ref: Ref, body: StudentPatch
) -> JSONResponse:
    return result(request.app.state.store.patch_student(student_ref, body))


@router.post("/students/local/{student_ref}/memberships")
def membership(
    request: Request, student_ref: Ref, body: MembershipRequest
) -> JSONResponse:
    return result(request.app.state.store.membership(student_ref, body))


@router.get("/students/local/{student_ref}/progress")
def progress(
    request: Request,
    student_ref: Ref,
    subject_ref: Ref | None = None,
    class_ref: Ref | None = None,
    from_time: str | None = None,
    to_time: str | None = None,
) -> JSONResponse:
    return result(
        request.app.state.store.progress(
            student_ref, subject_ref, class_ref, from_time, to_time
        )
    )


@router.get("/students/local/{student_ref}/progress.csv")
def progress_csv(
    request: Request,
    student_ref: Ref,
    subject_ref: Ref | None = None,
    class_ref: Ref | None = None,
) -> Response:
    data = request.app.state.store.progress(student_ref, subject_ref, class_ref)
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(
        [
            "student_id",
            "name",
            "exam",
            "status",
            "earned_points",
            "max_points",
            "percentage",
        ]
    )
    for exam in data["exams"]:
        # Spreadsheet text cells remain text even when a school/name/title starts
        # with a formula character. Numeric score cells keep their numeric type.
        def text(value: str) -> str:
            return (
                "'" + value
                if value.startswith(("=", "+", "-", "@", "\t", "\r"))
                else value
            )

        writer.writerow(
            [
                text(data["student"]["student_code"]),
                text(data["student"]["name"]),
                text(exam["title"]),
                exam["state"],
                exam["earned_points"],
                exam["max_points"],
                exam["percentage"],
            ]
        )
    return Response(
        stream.getvalue(),
        media_type="text/csv",
        headers={
            **HEADERS,
            "Content-Disposition": 'attachment; filename="student-progress.csv"',
        },
    )


@router.get("/students/local/{student_ref}/sheet")
def print_sheet(request: Request, student_ref: Ref) -> HTMLResponse:
    student = request.app.state.store.student(student_ref, active=True)
    template = load_template("a4-student-v1")
    pixels = render_sheet(template, student=student)
    image = base64.b64encode(cv2.imencode(".png", pixels)[1]).decode("ascii")
    # Browser text supports Unicode names without adding a font/PDF engine to
    # the Pi service. All image/style data are embedded for offline printing.
    code = html.escape(student["student_code"])
    name = html.escape(student["name"])
    return HTMLResponse(
        f"""<!doctype html><html lang="en"><meta charset="utf-8">
<title>Student exam sheet</title><style>
@page {{size:A4;margin:0}}*{{box-sizing:border-box}}body{{margin:0;background:#ddd}}
.sheet{{position:relative;width:210mm;height:297mm;margin:auto;background:white}}
.sheet img{{display:block;width:100%;height:100%}}
.name{{position:absolute;left:37mm;top:25.5mm;width:130mm;height:6mm;white-space:nowrap;
background:white;font:12pt sans-serif;unicode-bidi:plaintext}}
.code{{position:absolute;left:60mm;top:33mm;width:108mm;height:6mm;white-space:nowrap;
font:14pt sans-serif}}
@media print{{body{{background:white}}.sheet{{margin:0}}}}
</style><div class="sheet">
<img alt="A4 answer sheet with student identity QR"
src="data:image/png;base64,{image}"><span class="name">{name}</span>
<span class="code">{code}</span></div>
<script>
for (const el of document.querySelectorAll('.name,.code')) {{
  let size = parseFloat(getComputedStyle(el).fontSize);
  while (el.scrollWidth > el.clientWidth && size > 4) {{
    el.style.fontSize = (--size) + 'px';
  }}
}}
</script></html>""",
        headers=HEADERS,
    )


@router.get("/assessments/local")
def assessments(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
) -> JSONResponse:
    return result(request.app.state.store.assessments(limit, offset))


@router.patch("/assessments/local/{assessment_ref}")
def edit_assessment(
    request: Request, assessment_ref: Ref, body: AssessmentPatch
) -> JSONResponse:
    return result(request.app.state.store.patch_assessment(assessment_ref, body))


@router.get("/assessments/local/{assessment_ref}/assignments")
def assignments(request: Request, assessment_ref: Ref) -> JSONResponse:
    return result({"items": request.app.state.store.assignments(assessment_ref)})


@router.post("/assessments/local/{assessment_ref}/assignments")
def assign(
    request: Request, assessment_ref: Ref, body: AssignmentRequest
) -> JSONResponse:
    return result({"items": request.app.state.store.assign(assessment_ref, body)})


@router.patch("/assignments/local/{assignment_ref}")
def withdraw(
    request: Request, assignment_ref: Ref, body: WithdrawRequest
) -> JSONResponse:
    return result(request.app.state.store.withdraw(assignment_ref, body))


@router.get("/submissions/local/{submission_ref}/state")
def state(request: Request, submission_ref: Ref) -> JSONResponse:
    return result(request.app.state.store.submission_state(submission_ref))


@router.post("/submissions/local/{submission_ref}/student")
def link(
    request: Request, submission_ref: Ref, body: LinkStudentRequest
) -> JSONResponse:
    return result(request.app.state.store.link_student(submission_ref, body))


@router.post("/submissions/local/{submission_ref}/reviews")
def review(request: Request, submission_ref: Ref, body: ReviewRequest) -> JSONResponse:
    return result(request.app.state.store.review(submission_ref, body))


def group_routes(kind: str) -> None:
    @router.get(f"/{kind}/local", name=f"list_{kind}")
    def list_groups(request: Request, archived: bool = False) -> JSONResponse:
        return result({"items": request.app.state.store.groups(kind, archived)})

    @router.post(f"/{kind}/local", status_code=201, name=f"create_{kind}")
    def create_group(request: Request, body: GroupCreate) -> JSONResponse:
        return result(request.app.state.store.create_group(kind, body), 201)

    @router.patch(f"/{kind}/local/{{ref}}", name=f"update_{kind}")
    def patch_group(request: Request, ref: Ref, body: GroupPatch) -> JSONResponse:
        return result(request.app.state.store.patch_group(kind, ref, body))


group_routes("classes")
group_routes("subjects")
