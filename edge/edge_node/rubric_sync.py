"""Versioned rubric snapshots embedded in the existing Supabase exam JSON."""

import json
from typing import Any

from edge_node.paper_models import WrittenReference
from edge_node.student_schema import encode, paper_question_definitions


def normalize(refs: dict) -> str:
    return encode(
        {qid: WrittenReference(**ref).model_dump() for qid, ref in refs.items()}
    )


def split_exam(exam: dict[str, Any]) -> tuple[dict, dict | None]:
    """Keep printable templates and local question definitions free of answers."""
    definitions = []
    refs = {}
    versions = set()
    for question in exam["active_questions_json"]:
        q = dict(question)
        version = q.pop("rubric_revision", None)
        rubric = q.pop("written_rubric", None)
        if version is not None:
            versions.add(version)
        if rubric is not None:
            refs[q["id"]] = rubric
        definitions.append(q)
    if not versions:
        return exam, None
    expected = {
        c["id"]
        for c in exam["template_json"]["crops"]
        if c["kind"] in ("essay", "short_answer")
    }
    version = next(iter(versions))
    tagged = {q["id"] for q in exam["active_questions_json"] if "rubric_revision" in q}
    if (
        len(versions) != 1
        or type(version) is not int
        or version < 1
        or tagged != expected
        or (refs and set(refs) != expected)
    ):
        raise ValueError(f"Invalid rubric snapshot for exam {exam['id']}")
    return {**exam, "active_questions_json": definitions}, {
        "id": exam["id"],
        "revision": version,
        "refs_json": normalize(refs),
    }


def attach(exam: dict, snapshot: dict) -> tuple[list[dict], int]:
    """Recover omitted legacy written definitions and preserve all other fields."""
    questions = paper_question_definitions(
        exam["template_json"], exam["active_questions_json"]
    )
    refs = json.loads(snapshot["refs_json"])
    written = [
        i for i, q in enumerate(questions) if q["kind"] in ("essay", "short_answer")
    ]
    if not written or (refs and set(refs) != {questions[i]["id"] for i in written}):
        raise ValueError("Rubric does not match the saved questions")
    result = [dict(q) for q in questions]
    for i in written:
        q = result[i]
        q["rubric_revision"] = snapshot["revision"]
        q["written_rubric"] = refs.get(q["id"])
    return result, written[0]
