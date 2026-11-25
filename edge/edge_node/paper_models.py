"""Teacher-authored objective papers and their deterministic multi-page geometry."""

from math import ceil
from typing import Literal

from pydantic import Field, model_validator

from edge_node.layout import Box, Option, Question, Schema, Template, load_template
from edge_node.student_models import Reason, Ref, timestamp


class PaperQuestion(Schema):
    prompt: str = Field(min_length=1, max_length=240)
    kind: Literal["mcq", "true_false"] = "mcq"
    choices: list[str] = Field(default_factory=list, max_length=4)
    answer: Literal["A", "B", "C", "D", "T", "F"]
    points: float = Field(default=1, gt=0, le=100)

    @model_validator(mode="after")
    def valid_choices(self) -> "PaperQuestion":
        self.prompt = self.prompt.strip()
        labels = "ABCD" if self.kind == "mcq" else "TF"
        if self.answer not in labels:
            raise ValueError("Answer must match the question type")
        if self.kind == "true_false" and not self.choices:
            self.choices = ["True", "False"]
        if len(self.choices) != len(labels) or any(
            not c.strip() or len(c) > 160 for c in self.choices
        ):
            raise ValueError("Provide four MCQ choices or two true/false choices")
        if not self.prompt:
            raise ValueError("Question cannot be blank")
        self.choices = [c.strip() for c in self.choices]
        return self


class PaperCreate(Schema):
    title: str = Field(min_length=1, max_length=120)
    subject: str = Field(default="", max_length=80)
    date: str = Field(default="", max_length=40)
    class_name: str = Field(default="", max_length=80)
    instructions: str = Field(
        default="Fill one bubble completely for each question. Erase changes cleanly.",
        max_length=200,
    )
    questions: list[PaperQuestion] = Field(min_length=1, max_length=100)
    subject_ref: Ref | None = None
    due_at: str | None = None
    questions_per_page: int = Field(default=4, ge=1, le=4)

    @model_validator(mode="after")
    def valid_title(self) -> "PaperCreate":
        self.title = self.title.strip()
        self.due_at = timestamp(self.due_at)
        if not self.title:
            raise ValueError("Title cannot be blank")
        if ceil(len(self.questions) / self.questions_per_page) > 25:
            raise ValueError("Use at most 25 pages per exam")
        return self


class PaperKeyChange(Schema):
    answer_key: dict[str, str] = Field(min_length=1, max_length=100)
    reason: Reason


class PaperExport(Schema):
    student_refs: list[str] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def unique_students(self) -> "PaperExport":
        import re

        if len(set(self.student_refs)) != len(self.student_refs) or any(
            not re.fullmatch("[0-9a-f]{32}", ref) for ref in self.student_refs
        ):
            raise ValueError("Select unique canonical student UUIDs")
        return self


def paper_template(body: PaperCreate) -> tuple[Template, dict[str, str]]:
    base = load_template("a4-student-v1")
    questions = []
    for index, item in enumerate(body.questions):
        row = index % body.questions_per_page
        y = 580 + row * 375
        options = []
        labels = "ABCD" if item.kind == "mcq" else "TF"
        for j, (choice, text) in enumerate(zip(labels, item.choices, strict=True)):
            x = 200 + (j % 2) * 640
            oy = y + 140 + (j // 2) * 95
            options.append(
                Option(
                    label=choice,
                    text=text,
                    outline=Box(x=x, y=oy, width=43, height=43),
                    sample=Box(x=x + 11, y=oy + 11, width=21, height=21),
                )
            )
        questions.append(
            Question(
                id=f"q{index + 1}",
                kind=item.kind,
                prompt=item.prompt,
                page=index // body.questions_per_page + 1,
                points=item.points,
                bbox=Box(x=180, y=y, width=1280, height=330),
                options=options,
            )
        )
    template = Template(
        version=1,
        id="a4-packet-v1",
        title=body.title,
        width=1654,
        height=2339,
        dictionary=base.dictionary,
        markers=base.markers,
        questions=questions,
        crops=[],
        qr_zone=Box(x=1170, y=230, width=330, height=330),
        packet=True,
        page_count=ceil(len(questions) / body.questions_per_page),
        print_metadata=body.model_dump(
            include={"subject", "date", "class_name", "instructions"}
        ),
    )
    return template, {f"q{i + 1}": q.answer for i, q in enumerate(body.questions)}
