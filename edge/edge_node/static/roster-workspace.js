/* Offline-bundled teacher roster, CSV import, groups, review, and progress UI. */
"use strict";

export function initRosterWorkspace({ request, action, notice }) {
  const $ = (id) => document.getElementById(id);
  let studentsCache = [];
  let classesCache = [];
  let assessmentsCache = [];
  let pendingPreviewId = null;
  let selectedSubmission = null;

  async function refreshFreshness() {
    try {
      const sync = await request("/sync/status");
      const last = sync.last_sync_at || "never";
      const conflicts = sync.open_conflicts ?? 0;
      const pending = sync.total_pending ?? 0;
      $("progress-freshness").textContent =
        `Metadata freshness: last sync ${last} · ${pending} pending · ${conflicts} open conflict(s)`;
    } catch {
      $("progress-freshness").textContent = "Metadata freshness: offline local mode";
    }
  }

  async function loadRoster() {
    const query = encodeURIComponent($("roster-search").value.trim());
    const classRef = encodeURIComponent($("roster-class-filter").value);
    const archived = $("roster-archived").checked ? "true" : "false";
    const data = await request(
      `/students/local?query=${query}&class_ref=${classRef}&archived=${archived}&limit=100`,
    );
    studentsCache = data.items || [];
    $("roster-count-pill").textContent = `${studentsCache.length} student(s)`;

    const tbody = $("roster-tbody");
    tbody.replaceChildren();
    for (const s of studentsCache) {
      const tr = document.createElement("tr");
      const tdId = document.createElement("td");
      tdId.textContent = s.student_code;
      const tdName = document.createElement("td");
      tdName.textContent = s.name;
      const tdEmail = document.createElement("td");
      tdEmail.textContent = s.email || "—";
      const tdAct = document.createElement("td");
      tdAct.className = "toolbar";

      const qrLink = document.createElement("a");
      qrLink.href = `/students/local/${s.id}/sheet`;
      qrLink.target = "_blank";
      qrLink.className = "text-link";
      qrLink.textContent = "QR sheet";

      const progBtn = document.createElement("button");
      progBtn.type = "button";
      progBtn.textContent = "Progress";
      progBtn.addEventListener("click", () =>
        action(async () => {
          $("progress-student-select").value = s.id;
          await loadProgress(s.id);
          location.hash = "#progress";
        }),
      );

      const archBtn = document.createElement("button");
      archBtn.type = "button";
      archBtn.textContent = s.archived ? "Restore" : "Archive";
      archBtn.addEventListener("click", () =>
        action(async () => {
          await request(`/students/local/${s.id}`, "PATCH", {
            expected_revision: s.revision,
            archived: !s.archived,
          });
          await refreshAll();
          notice(`${s.archived ? "Restored" : "Archived"} ${s.name}.`);
        }),
      );

      tdAct.append(qrLink, progBtn, archBtn);
      tr.append(tdId, tdName, tdEmail, tdAct);
      tbody.append(tr);
    }

    // Keep student dropdowns synced
    for (const selId of [
      "assign-student-select",
      "link-student-select",
      "progress-student-select",
    ]) {
      const sel = $(selId);
      const prev = sel.value;
      sel.replaceChildren();
      if (selId === "assign-student-select") {
        const opt = document.createElement("option");
        opt.value = "";
        opt.textContent = "Assign to student…";
        sel.append(opt);
      }
      for (const s of studentsCache) {
        const opt = document.createElement("option");
        opt.value = s.id;
        opt.textContent = `${s.student_code} — ${s.name}`;
        sel.append(opt);
      }
      if (prev && [...sel.options].some((o) => o.value === prev)) {
        sel.value = prev;
      }
    }
  }

  async function loadGroupsAndAssessments() {
    const [clsData, subData, assData] = await Promise.all([
      request("/classes/local"),
      request("/subjects/local"),
      request("/assessments/local"),
    ]);
    classesCache = clsData.items || [];
    const subjects = subData.items || [];
    assessmentsCache = assData.items || [];

    $("classes-pill").textContent = String(classesCache.length);
    const clsList = $("classes-list");
    clsList.replaceChildren();
    for (const c of classesCache) {
      const li = document.createElement("li");
      li.textContent = `${c.code} · ${c.name}`;
      clsList.append(li);
    }

    for (const selId of ["roster-class-filter", "assign-class-select"]) {
      const sel = $(selId);
      const prev = sel.value;
      sel.replaceChildren();
      const blank = document.createElement("option");
      blank.value = "";
      blank.textContent =
        selId === "roster-class-filter" ? "All classes" : "Assign to class…";
      sel.append(blank);
      for (const c of classesCache) {
        const opt = document.createElement("option");
        opt.value = c.id;
        opt.textContent = `${c.code} — ${c.name}`;
        sel.append(opt);
      }
      if (prev && [...sel.options].some((o) => o.value === prev)) {
        sel.value = prev;
      }
    }

    $("subjects-pill").textContent = String(subjects.length);
    const subList = $("subjects-list");
    subList.replaceChildren();
    for (const sub of subjects) {
      const li = document.createElement("li");
      li.textContent = `${sub.code} · ${sub.name}`;
      subList.append(li);
    }

    $("assessments-pill").textContent = String(assessmentsCache.length);
    const assSel = $("assessment-select");
    const prevAss = assSel.value;
    assSel.replaceChildren();
    for (const a of assessmentsCache) {
      const opt = document.createElement("option");
      opt.value = a.id;
      opt.textContent = `${a.title}${a.closed_at ? " (Closed)" : ""}`;
      assSel.append(opt);
    }
    if (prevAss && [...assSel.options].some((o) => o.value === prevAss)) {
      assSel.value = prevAss;
    }
    await loadAssignmentsForSelected();
  }

  async function loadAssignmentsForSelected() {
    const assId = $("assessment-select").value;
    const list = $("assignments-list");
    list.replaceChildren();
    if (!assId) return;
    const data = await request(`/assessments/local/${assId}/assignments`);
    for (const item of data.items || []) {
      const li = document.createElement("li");
      const label = document.createElement("span");
      label.textContent = `${item.student_code || item.student_ref.slice(0, 8)} ${item.student_name || ""} · ${item.withdrawn_at ? "Withdrawn" : "Active"}`;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = item.withdrawn_at ? "Restore" : "Withdraw";
      btn.addEventListener("click", () =>
        action(async () => {
          await request(`/assignments/local/${item.id}`, "PATCH", {
            expected_revision: item.revision,
            reason: item.withdrawn_at
              ? "Restored in local dashboard"
              : "Withdrawn in local dashboard",
            withdrawn: !item.withdrawn_at,
          });
          await loadAssignmentsForSelected();
          notice("Updated assignment status.");
        }),
      );
      li.append(label, btn);
      list.append(li);
    }
  }

  async function loadReviewQueue() {
    const unassigned = $("review-unassigned-only").checked ? "true" : "false";
    const data = await request(`/submissions/local?unassigned=${unassigned}&limit=50`);
    const items = data.items || [];
    $("review-count-pill").textContent = `${items.length} scan(s)`;
    const ul = $("review-queue");
    ul.replaceChildren();
    for (const sub of items) {
      const li = document.createElement("li");
      const lbl = document.createElement("span");
      lbl.textContent = `${sub.id.slice(0, 8)} · ${sub.student_id || "unassigned"} · ${sub.objective_score}/${sub.objective_max_score}`;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = "Inspect";
      btn.addEventListener("click", () =>
        action(() => inspectSubmission(sub.id)),
      );
      li.append(lbl, btn);
      ul.append(li);
    }
  }

  async function inspectSubmission(submissionId) {
    const state = await request(`/submissions/local/${submissionId}/state`);
    selectedSubmission = state;
    $("review-detail").hidden = false;
    $("review-status-pill").textContent =
      `${state.identity_status} · ${state.grading_status}`;
    $("review-meta").textContent =
      `Submission ${state.id} · exam ${state.exam_id.slice(0, 8)} · rev ${state.revision}`;

    const img = $("review-annotated-img");
    img.src = `/grade/${state.id}/images/annotated?t=${Date.now()}`;
    img.hidden = false;

    const container = $("review-question-inputs");
    container.replaceChildren();
    const activeRev = (state.grading_revisions || []).find(
      (r) => r.id === state.active_grading_revision_ref,
    );
    if (activeRev) {
      $("review-meta").textContent += ` · Selected score ${activeRev.earned_points}/${activeRev.max_points}`;
    }
    const answers = activeRev?.answers || [];
    for (const ans of answers) {
      const lbl = document.createElement("label");
      lbl.textContent = `${ans.question_id} (max ${ans.max_points})`;
      const inp = document.createElement("input");
      inp.type = "number";
      inp.step = "0.25";
      inp.min = "0";
      inp.max = String(ans.max_points);
      inp.value = String(ans.awarded_points);
      inp.dataset.qid = ans.question_id;
      lbl.append(inp);
      if (ans.feedback) lbl.append(document.createTextNode(` · ${ans.feedback}`));
      container.append(lbl);
    }
    $("review-history-log").textContent = JSON.stringify(
      state.grading_revisions || [],
      null,
      2,
    );
  }

  async function loadProgress(studentId) {
    const target = studentId || $("progress-student-select").value;
    if (!target) return;
    const prog = await request(`/students/local/${target}/progress`);
    const avg = prog.average_percentage;
    $("prog-avg-pill").textContent = avg == null ? "—" : `${avg.toFixed(2)}%`;
    $("prog-points-meta").textContent =
      `Earned ${prog.earned_points ?? 0} / ${prog.possible_points ?? 0} points`;

    const counts = prog.counts || {};
    $("prog-counts-pill").textContent =
      `Graded: ${counts.graded ?? 0} · Missing: ${counts.missing ?? 0}`;
    $("prog-status-meta").textContent =
      `Graded ${counts.graded ?? 0} · Pending ${counts.pending ?? 0} · Open ${counts.open ?? 0} · Missing ${counts.missing ?? 0} · Withdrawn ${counts.withdrawn ?? 0}`;

    const csvLink = $("progress-csv-link");
    csvLink.href = `/students/local/${target}/progress.csv`;
    csvLink.hidden = false;

    const tbody = $("progress-tbody");
    tbody.replaceChildren();
    for (const item of prog.exams || []) {
      const tr = document.createElement("tr");
      const tdTitle = document.createElement("td");
      tdTitle.textContent = item.title;
      const tdSubj = document.createElement("td");
      tdSubj.textContent = item.subject_name || "—";
      const tdStatus = document.createElement("td");
      tdStatus.textContent = item.state;
      const tdScore = document.createElement("td");
      tdScore.textContent =
        item.earned_points == null
          ? `— / ${item.max_points}`
          : `${item.earned_points} / ${item.max_points}`;
      const tdUpd = document.createElement("td");
      tdUpd.textContent = item.due_at || item.closed_at || "—";
      tr.append(tdTitle, tdSubj, tdStatus, tdScore, tdUpd);
      tbody.append(tr);
    }
    await refreshFreshness();
  }

  async function refreshAll() {
    await Promise.all([loadRoster(), loadGroupsAndAssessments(), loadReviewQueue()]);
    await loadProgress();
  }

  // Event listeners
  $("roster-refresh").addEventListener("click", () => action(loadRoster));
  $("roster-search").addEventListener("input", () => action(loadRoster));
  $("roster-class-filter").addEventListener("change", () => action(loadRoster));
  $("roster-archived").addEventListener("change", () => action(loadRoster));

  $("student-create-form").addEventListener("submit", (e) => {
    e.preventDefault();
    action(async () => {
      await request("/students/local", "POST", {
        student_code: $("stu-code").value.trim(),
        name: $("stu-name").value.trim(),
        email: $("stu-email").value.trim() || null,
      });
      $("stu-code").value = "";
      $("stu-name").value = "";
      $("stu-email").value = "";
      await refreshAll();
      notice("Added student to local roster.");
    });
  });

  $("csv-file").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (file) $("csv-text").value = await file.text();
  });

  $("csv-preview-btn").addEventListener("click", () =>
    action(async () => {
      const res = await request("/students/local/import/preview", "POST", {
        csv_text: $("csv-text").value,
        class_refs: [],
      });
      pendingPreviewId = res.preview_id;
      $("csv-commit-btn").disabled = !pendingPreviewId || res.errors?.length > 0;
      $("csv-preview-log").textContent = JSON.stringify(res, null, 2);
      notice("CSV preview ready.");
    }),
  );

  $("csv-commit-btn").addEventListener("click", () =>
    action(async () => {
      if (!pendingPreviewId) return;
      const res = await request("/students/local/import/commit", "POST", {
        preview_id: pendingPreviewId,
        link_submission_ids: [],
      });
      pendingPreviewId = null;
      $("csv-commit-btn").disabled = true;
      $("csv-preview-log").textContent = JSON.stringify(res, null, 2);
      await refreshAll();
      notice("Committed CSV roster import.");
    }),
  );

  $("groups-refresh").addEventListener("click", () =>
    action(loadGroupsAndAssessments),
  );
  $("class-create-form").addEventListener("submit", (e) => {
    e.preventDefault();
    action(async () => {
      await request("/classes/local", "POST", {
        code: $("cls-code").value.trim(),
        name: $("cls-name").value.trim(),
      });
      $("cls-code").value = "";
      $("cls-name").value = "";
      await loadGroupsAndAssessments();
      notice("Created class.");
    });
  });

  $("subject-create-form").addEventListener("submit", (e) => {
    e.preventDefault();
    action(async () => {
      await request("/subjects/local", "POST", {
        code: $("sub-code").value.trim(),
        name: $("sub-name").value.trim(),
      });
      $("sub-code").value = "";
      $("sub-name").value = "";
      await loadGroupsAndAssessments();
      notice("Created subject.");
    });
  });

  $("assessment-select").addEventListener("change", () =>
    action(loadAssignmentsForSelected),
  );
  $("assessment-close-btn").addEventListener("click", () =>
    action(async () => {
      const ass = assessmentsCache.find(
        (a) => a.id === $("assessment-select").value,
      );
      if (!ass) return;
      await request(`/assessments/local/${ass.id}`, "PATCH", {
        expected_revision: ass.revision,
        closed_at: new Date().toISOString(),
      });
      await loadGroupsAndAssessments();
      await loadProgress();
      notice("Closed assessment; overdue unsubmitted work now counts as missing.");
    }),
  );
  $("assessment-reopen-btn").addEventListener("click", () =>
    action(async () => {
      const ass = assessmentsCache.find(
        (a) => a.id === $("assessment-select").value,
      );
      if (!ass) return;
      await request(`/assessments/local/${ass.id}`, "PATCH", {
        expected_revision: ass.revision,
        closed_at: null,
      });
      await loadGroupsAndAssessments();
      await loadProgress();
      notice("Reopened assessment.");
    }),
  );

  $("assign-class-btn").addEventListener("click", () =>
    action(async () => {
      const ass = assessmentsCache.find(
        (a) => a.id === $("assessment-select").value,
      );
      const clsId = $("assign-class-select").value;
      if (!ass || !clsId) return;
      await request(`/assessments/local/${ass.id}/assignments`, "POST", {
        expected_revision: ass.revision,
        class_refs: [clsId],
        student_refs: [],
      });
      await loadGroupsAndAssessments();
      notice("Assigned assessment to class.");
    }),
  );

  $("assign-student-btn").addEventListener("click", () =>
    action(async () => {
      const ass = assessmentsCache.find(
        (a) => a.id === $("assessment-select").value,
      );
      const stuId = $("assign-student-select").value;
      if (!ass || !stuId) return;
      await request(`/assessments/local/${ass.id}/assignments`, "POST", {
        expected_revision: ass.revision,
        class_refs: [],
        student_refs: [stuId],
      });
      await loadGroupsAndAssessments();
      notice("Assigned assessment to student.");
    }),
  );

  $("review-refresh").addEventListener("click", () => action(loadReviewQueue));
  $("review-unassigned-only").addEventListener("change", () =>
    action(loadReviewQueue),
  );

  $("link-student-btn").addEventListener("click", () =>
    action(async () => {
      if (!selectedSubmission) return;
      const stuId = $("link-student-select").value;
      if (!stuId) return;
      const updated = await request(
        `/submissions/local/${selectedSubmission.id}/student`,
        "POST",
        {
          student_ref: stuId,
          reason: $("link-reason").value.trim() || "Teacher manual link",
          expected_revision: selectedSubmission.revision,
        },
      );
      selectedSubmission = updated;
      await inspectSubmission(updated.id);
      await loadReviewQueue();
      await loadProgress();
      notice("Linked submission to student.");
    }),
  );

  $("teacher-review-form").addEventListener("submit", (e) => {
    e.preventDefault();
    action(async () => {
      if (!selectedSubmission) return;
      const scores = {};
      for (const inp of document.querySelectorAll(
        "#review-question-inputs input[data-qid]",
      )) {
        scores[inp.dataset.qid] = Number(inp.value);
      }
      const updated = await request(
        `/submissions/local/${selectedSubmission.id}/reviews`,
        "POST",
        {
          expected_revision: selectedSubmission.revision,
          scores,
          feedback: {},
          reason: $("rev-reason").value.trim(),
          reviewer: $("rev-reviewer").value.trim() || "Teacher",
          finalize: $("rev-finalize").checked,
        },
      );
      selectedSubmission = updated;
      $("rev-reason").value = "";
      await inspectSubmission(updated.id);
      await loadReviewQueue();
      await loadProgress();
      notice("Saved teacher grading revision.");
    });
  });

  $("progress-refresh").addEventListener("click", () =>
    action(() => loadProgress()),
  );
  $("progress-student-select").addEventListener("change", () =>
    action(() => loadProgress()),
  );
  $("progress-print-btn").addEventListener("click", () => window.print());

  return { refreshAll, refreshFreshness };
}
