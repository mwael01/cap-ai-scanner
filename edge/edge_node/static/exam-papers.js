import { mountPaperEditor } from "./paper-editor.js";
"use strict";

const $ = (id) => document.getElementById(id);
const notice = (message) => { $("paper-notice").textContent = message; };
async function api(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === "string" ? error.detail : JSON.stringify(error.detail || response.statusText));
  }
  return response;
}
const json = (value) => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(value) });
const readPaper = mountPaperEditor($("paper-editor"));
function option(value, label) {
  const element = document.createElement("option");
  element.value = value; element.textContent = label;
  return element;
}
let savedPapers = [];

function selectedStudents() {
  return [...$("paper-students").selectedOptions].map((student) => student.value);
}

function updatePrintSelection() {
  const count = selectedStudents().length;
  const pages = savedPapers.find((paper) => paper.id === $("paper-exam").value)?.template.page_count;
  const pdfs = pages ? Math.ceil(count / Math.floor(50 / pages)) : 0;
  $("print-selection").textContent = `${count} selected${pdfs ? ` · ${count * pages} pages across ${pdfs} ${pdfs === 1 ? "PDF" : "PDFs"}` : ""}`;
}

function renderKey() {
  const exam = savedPapers.find((paper) => paper.id === $("paper-exam").value);
  $("key-reason").value = "";
  $("key-questions").replaceChildren(...(exam?.template.questions || []).map((q) => {
    const label = document.createElement("label");
    label.textContent = q.prompt || q.id;
    const select = document.createElement("select");
    select.dataset.question = q.id;
    select.replaceChildren(...q.options.map((o) => option(o.label, o.text || o.label)));
    select.value = exam.answer_key[q.id];
    label.append(select);
    return label;
  }));
  updatePrintSelection();
}

async function refresh() {
  const selected = $("paper-exam").value;
  const [exams, subjects] = await Promise.all([
    api("/papers/local").then((response) => response.json()),
    api("/subjects/local").then((response) => response.json()),
  ]);
  const subject = $("paper-subject");
  const previous = subject.value;
  subject.replaceChildren(option("", "No subject"), ...subjects.items.filter((s) => !s.archived).map((s) => option(s.id, s.name)));
  if ([...subject.options].some((o) => o.value === previous)) subject.value = previous;
  savedPapers = exams.items;
  $("paper-exam").replaceChildren(option("", "Choose a prepared exam…"), ...exams.items.map((e) => option(e.id, `${e.title} · ${e.id.slice(0, 8)}`)));
  if (exams.items.some((e) => e.id === selected)) $("paper-exam").value = selected;
  else if (exams.items.length) $("paper-exam").value = exams.items[0].id;
  renderKey();
  const students = [];
  for (let offset = 0; offset < 5000; offset += 100) {
    const batch = await (await api(`/students/local?limit=100&offset=${offset}`)).json();
    students.push(...batch.items);
    if (batch.items.length < 100) break;
  }
  const selectedRefs = new Set(selectedStudents());
  const activeStudents = students.filter((student) => !student.archived);
  $("paper-students").replaceChildren(...activeStudents.map((student) => {
    const entry = option(student.id, `${student.student_code} · ${student.name}`);
    entry.selected = selectedRefs.has(student.id);
    return entry;
  }));
  updatePrintSelection();
  await refreshAttempts();
}
function examId() {
  const id = $("paper-exam").value;
  if (!id) throw new Error("Choose a saved exam first.");
  return id;
}
async function refreshAttempts() {
  const result = await (await api("/papers/local/attempts")).json();
  result.items = result.items.filter((a) => a.exam_id === $("paper-exam").value || (a.superseded && !a.submission_ref));
  $("attempts").replaceChildren(...result.items.map((a) => {
    const li = document.createElement("li");
    li.textContent = `${a.student_code} · ${a.name}: ${a.scanned_pages}/${a.page_count} pages · ${a.submission_ref ? "complete - see student progress/review" : a.superseded ? "fresh copy required" : "pending pages"} · copy ${a.id.slice(0, 12)}`;
    for (const page of a.received_pages || []) {
      const link = document.createElement("a");
      link.href = `/papers/local/attempts/${a.id}/pages/${page}/images/annotated`;
      link.target = "_blank"; link.rel = "noreferrer";
      link.textContent = ` · View page ${page}`;
      li.append(link);
    }
    return li;
  }));
}
let currentScan = 0;
function showScan(result) {
  const generation = ++currentScan;
  const status = result.paper_status;
  const score = result.grading;
  const studentLabel = [...$("paper-students").options].find((s) => s.value === result.student_ref)?.textContent || result.student_ref || "Unassigned";
  const pendingWritten = score?.crops?.filter((crop) => crop.status === "pending_heavy_ai").length || 0;
  const localScore = score?.objective_max_score
    ? `Objective score${status?.complete ? "" : " for this page"}: ${score.objective_score}/${score.objective_max_score}.`
    : "";
  $("scan-result").textContent = status
    ? [
        studentLabel,
        `${status.complete ? "All pages received" : "Waiting for pages"}${status.duplicate ? " · duplicate page retained" : ""}. Pages ${status.received_pages.join(", ")} of ${status.page_count}.`,
        status.missing_pages.length && `Missing pages ${status.missing_pages.join(", ")}.`,
        localScore,
        pendingWritten && `Written responses saved for AI grading (${pendingWritten}).`,
        score.needs_review && "Teacher review required for uncertain marks.",
        `Processing took ${result.total_ms} ms.`,
      ].filter(Boolean).join("\n")
    : JSON.stringify(result, null, 2);
  const annotated = result.images?.[`page${status?.page}_annotated`] || result.images?.annotated;
  $("page-overlay").hidden = !annotated;
  if (annotated) $("page-overlay").src = annotated;
  if (pendingWritten && status?.submission_id) {
    const update = async () => {
      if (generation !== currentScan) return;
      try {
        const score = await (await api("/submissions/local/" + encodeURIComponent(status.submission_id) + "/score")).json();
        if (generation !== currentScan) return;
        if (score.grading_status !== "pending_heavy_ai") {
          const time = Number.isFinite(score.ai_ms) ? " · AI " + (score.ai_ms / 1000).toFixed(3) + " s" : "";
          const checking = score.grading_note === "AI grade · Checking handwriting";
          $("scan-result").textContent = studentLabel + "\nGrade " + score.earned_points + "/" + score.max_points + time
            + (checking ? " · Checking handwriting" : score.grading_status === "needs_review" ? " · Check uncertain marks" : " · Grading complete");
          if (!checking) return;
        } else if (score.ai_attempts == null) {
          $("scan-result").textContent = studentLabel + "\nSet model answers on the scanner to grade written responses.";
          return;
        }
      } catch {
        if (generation !== currentScan) return;
      }
      setTimeout(update, 2000);
    };
    void update();
  }
}
function action(id, work) {
  $(id).addEventListener("click", async () => {
    const controls = [...document.querySelectorAll("button, #paper-exam, #paper-students")];
    controls.forEach((control) => { control.disabled = true; });
    notice("Working…");
    try { notice((await work()) || "Ready."); }
    catch (error) { notice(error.message); }
    finally { controls.forEach((control) => { control.disabled = false; }); }
  });
}
action("update-key", async () => {
  const answer_key = Object.fromEntries(
    Array.from($("key-questions").querySelectorAll("select"), (field) => [field.dataset.question, field.value]),
  );
  const result = await (await api(`/papers/local/${examId()}/answer-key`, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({answer_key, reason: $("key-reason").value}),
  })).json();
  await refresh();
  $("paper-exam").value = result.exam.id;
  renderKey();
  await refreshAttempts();
  return `Regraded ${result.regraded}. Needs review ${result.review_required}. Skipped ${result.skipped}. Download a fresh PDF.`;
});

action("prepare", async () => {
  const body = readPaper();
  body.subject_ref = $("paper-subject").value.trim() || null;
  const due = $("paper-due").value;
  body.due_at = due ? new Date(due).toISOString() : null;
  const exam = await (await api("/papers/local", json(body))).json();
  await refresh();
  $("paper-exam").value = exam.id;
  renderKey();
  await refreshAttempts();
  return "Exam saved. Select students to download their PDFs.";
});
action("refresh", refresh);
action("add-student", async () => {
  const student_code = $("new-student-code").value.trim();
  const name = $("new-student-name").value.trim();
  if (!student_code || !name) throw new Error("Enter both the school ID and student name.");
  const student = await (await api("/students/local", json({ student_code, name }))).json();
  await refresh();
  const entry = [...$("paper-students").options].find((item) => item.value === student.id);
  if (entry) entry.selected = true;
  updatePrintSelection();
  $("new-student-code").value = ""; $("new-student-name").value = "";
});
action("refresh-attempts", refreshAttempts);
$("paper-students").addEventListener("change", updatePrintSelection);
$("select-students").addEventListener("click", () => {
  for (const entry of $("paper-students").options) entry.selected = true;
  updatePrintSelection();
});
$("clear-students").addEventListener("click", () => {
  $("paper-students").selectedIndex = -1;
  updatePrintSelection();
});
action("download", async () => {
  const refs = selectedStudents();
  if (!refs.length) throw new Error("Select at least one student.");
  const id = examId();
  const exam = savedPapers.find((paper) => paper.id === id);
  const studentsPerBatch = Math.floor(50 / exam.template.page_count);
  const batches = Math.ceil(refs.length / studentsPerBatch);
  const downloads = $("pdf-downloads");
  for (const link of downloads.querySelectorAll("a")) URL.revokeObjectURL(link.href);
  downloads.replaceChildren();
  let ready = 0;
  try {
    for (let start = 0; start < refs.length; start += studentsPerBatch) {
      const student_refs = refs.slice(start, start + studentsPerBatch);
      const batch = start / studentsPerBatch + 1;
      notice(`Generating PDF ${batch} of ${batches}. ${ready} students ready to download.`);
      const response = await api(`/papers/local/${id}/pdf`, json({ student_refs }));
      const exportId = response.headers.get("X-Storage-Path")?.split("/").pop()?.slice(0, 12);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await response.blob());
      link.download = `exam-${id.slice(0, 12)}-${exportId || batch}.pdf`;
      const studentLabel = student_refs.length === 1 ? "student" : "students";
      const pages = student_refs.length * exam.template.page_count;
      link.textContent = `Download PDF ${batch} · ${student_refs.length} ${studentLabel} · ${pages} ${pages === 1 ? "page" : "pages"}`;
      const item = document.createElement("li");
      item.append(link);
      downloads.append(item);
      ready += student_refs.length;
      if (batches === 1) link.click();
    }
  } catch (error) {
    throw new Error(`${ready} of ${refs.length} students ready to download. ${error.message}`);
  }
  return `${batches} ${batches === 1 ? "PDF" : "PDFs"} ready for ${ready} students.`;
});
action("capture", async () => {
  showScan(await (await api("/grade", json({ exam_id: examId() }))).json());
  await refreshAttempts();
});
action("upload", async () => {
  const id = examId();
  if (!$("page-files").files.length) throw new Error("Choose one or more JPEG pages.");
  for (const file of $("page-files").files) {
    showScan(await (await api(`/api/scan/upload?exam_id=${id}`, { method: "POST", headers: { "Content-Type": "image/jpeg" }, body: file })).json());
  }
  await refreshAttempts();
});
$("paper-exam").addEventListener("change", () => { renderKey(); refreshAttempts().catch((error) => notice(error.message)); });
refresh().catch((error) => notice(error.message));
