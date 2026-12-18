import { orientImage, rotatePoint } from "./camera-view.js";

const $ = (id) => document.getElementById(id);
const exam = $("target-exam");
const toggle = $("scan-toggle");
const preview = $("preview");
const previewToggle = $("preview-toggle");
const phases = {
  paused: "Paused",
  waiting_for_paper: "Waiting for paper",
  moving: "Hold the paper still",
  hold_still: "Paper detected",
  markers_missing: "Check corner markers",
  invalid_markers: "Check page alignment",
  remove_paper: "Ready for the next page",
  queue_full: "Queue full",
  storage_unavailable: "Capture storage needs attention",
  unavailable: "Camera needs attention",
};
const gradingStates = {
  final: "Final",
  pending_heavy_ai: "Written grading pending",
  needs_review: "Teacher review required",
};
let status;
let camera;
let busy = false;
let resultsRequest = 0;
let events;
let timer;
let prepareTimer;
let activeUntil = Date.now() + 300000;

async function prepareWritten() {
  clearTimeout(prepareTimer);
  const target = exam.value;
  const label = $("ai-readiness");
  if (!target || document.hidden || Date.now() > activeUntil) {
    label.hidden = true;
    return;
  }
  const path = "/exams/local/" + encodeURIComponent(target) + "/written/prepare";
  const {state} = await request(path, {}).catch(() => ({state: "unavailable"}));
  if (target !== exam.value) return;
  $("written-settings").textContent = state === "idle" || state === "unavailable"
    ? "Automatic written grading" : "Automatic written grading · Enabled";
  label.hidden = state === "idle";
  label.textContent = {loading: "AI warming up", ready: "AI ready",
    unavailable: "AI warm-up failed · Scans will be saved"}[state] || "";
  clearTimeout(prepareTimer);
  if (!label.hidden) prepareTimer = setTimeout(prepareWritten, state === "loading" ? 1500 : 60000);
}

function beginWarmup() {
  activeUntil = Date.now() + 300000;
  void prepareWritten();
}

async function request(path, data, timeout = 10000) {
  const response = await fetch(path, {
    cache: "no-store",
    signal: AbortSignal.timeout(timeout),
    ...(data && {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    }),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Scanner request failed.");
  return result;
}

function showError(message) {
  $("scan-error").textContent = message;
  $("scan-error").hidden = !message;
}

function fillRows(id, rows, empty) {
  const tbody = $(id);
  tbody.replaceChildren();
  if (!rows.length) {
    const cell = tbody.insertRow().insertCell();
    cell.colSpan = tbody.closest("table").tHead.rows[0].cells.length;
    cell.textContent = empty;
  }
  for (const values of rows) {
    const row = tbody.insertRow();
    for (const value of values) row.insertCell().append(value);
  }
}

function writtenReview(item) {
  if (item.grading_status === "final" && item.grading_note?.startsWith("AI grade")) {
    return item.grading_note;
  }
  if (item.grading_status !== "pending_heavy_ai") {
    return gradingStates[item.grading_status] || item.grading_status;
  }
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = item.ai_attempts == null ? (item.has_rubric ? "Grade saved answers" : "Set model answers") :
    item.ai_attempts ? "Retrying AI grading" : "AI grading in progress";
  if (item.ai_attempts == null) {
    button.onclick = async () => {
      if (!item.has_rubric) return $("written-settings").click();
      try {
        await request("/submissions/local/" + encodeURIComponent(item.id) + "/queue-written", {});
        await showScores();
      } catch (error) { showError(error.message); }
    };
    return button;
  }
  button.onclick = async () => {
    const path = "/submissions/local/" + encodeURIComponent(item.id);
    const dialog = document.createElement("dialog");
    dialog.className = "written-review";
    dialog.innerHTML = `<button type="button" style="float:right">Close</button>
      <h2>Written answers</h2>
      <p>Automatic grades appear when ready. Individual previews leave saved marks unchanged.</p>
      <section>Loading crops…</section>`;
    dialog.querySelector("button").onclick = () => dialog.close();
    dialog.onclose = () => dialog.remove();
    document.body.append(dialog);
    dialog.showModal();
    const section = dialog.querySelector("section");
    try {
      const report = await request(path);
      section.replaceChildren();
      const enqueue = document.createElement("button");
      enqueue.textContent = "Queue all saved answers with exam references";
      enqueue.onclick = async () => {
        try {
          await request(path + "/queue-written", {});
          enqueue.disabled = true;
          enqueue.textContent = "Queued for automatic grading";
        } catch (error) { showError(error.message); dialog.close(); }
      };
      section.append(enqueue);
      for (const crop of report.grading.crops) {
        if (!["short_answer", "essay"].includes(crop.kind)) continue;
        const form = document.createElement("form");
        form.innerHTML = `<h3></h3><img style="max-width:100%" alt="Written answer">
          <label>Teacher reference<textarea required maxlength="4000" rows="3" style="display:block;width:100%"></textarea></label>
          <button type="submit">Preview score</button>
          <output style="display:block;white-space:pre-wrap;overflow-wrap:anywhere" aria-live="polite"></output>`;
        form.querySelector("h3").textContent = crop.id + " · " + crop.points + " points";
        const image = form.querySelector("img");
        if (report.images?.[crop.id]) image.src = report.images[crop.id];
        else image.hidden = true;
        const answer = form.querySelector("textarea");
        const submit = form.querySelector("button");
        const output = form.querySelector("output");
        answer.oninput = () => output.textContent = "";
        form.onsubmit = async (e) => {
          e.preventDefault();
          submit.disabled = answer.disabled = true;
          output.textContent = "Reading and scoring… The first request may take longer.";
          try {
            const draft = await request(path + "/written/" + encodeURIComponent(crop.id),
              { model_answer: answer.value }, 135000);
            const q = draft.questions[0];
            output.textContent = [
              "Preview · " + q.awarded_points + "/" + q.max_points,
              "OCR · " + (q.ocr_text || "No text detected"),
              "OCR confidence · " + Math.round(100 * q.ocr_confidence) + "%",
              q.feedback,
              "OCR " + gradingTime(q.ocr_ms) + " · Grading " + gradingTime(q.grading_ms),
            ].join("\n");
          } catch (error) {
            output.textContent = error.message;
          } finally {
            submit.disabled = answer.disabled = false;
          }
        };
        section.append(form);
      }
    } catch (error) {
      section.textContent = error.message;
    }
  };
  return button;
}

function gradingTime(ms) {
  if (!Number.isFinite(ms)) return "—";
  if (ms > 0 && ms < 1) return "<0.001 s";
  return `${(ms / 1000).toFixed(3)} s`;
}

function timing(item) {
  if (Number.isFinite(item.grading_total_ms)) {
    const total = "Total " + gradingTime(item.grading_total_ms);
    return Number.isFinite(item.ai_ms) ? total + " · AI " + gradingTime(item.ai_ms) : total;
  }
  if (Number.isFinite(item.historical_elapsed_ms)) {
    return "Elapsed " + gradingTime(item.historical_elapsed_ms) + " (archived)";
  }
  if (Number.isFinite(item.ai_ms)) {
    const first = "AI " + gradingTime(item.ai_ms);
    return Number.isFinite(item.refinement_ms)
      ? first + " · Recheck " + gradingTime(item.refinement_ms) : first;
  }
  if (Number.isFinite(item.ai_inference_ms)) {
    const first = "AI ≥ " + gradingTime(item.ai_inference_ms);
    return Number.isFinite(item.recheck_inference_ms)
      ? first + " · Recheck ≥ " + gradingTime(item.recheck_inference_ms) : first;
  }
  if (item.grading_status === "pending_heavy_ai" || item.grading_note?.startsWith("AI")) return "—";
  return Number.isFinite(item.grading_ms) ? "OMR " + gradingTime(item.grading_ms) : "—";
}

function evidence(job) {
  const links = document.createElement("span");
  for (const [label, url] of [["Annotated", job.annotated_url], ["Original", job.raw_url], ["Report", job.report_url]]) {
    if (!url) continue;
    const link = document.createElement("a");
    link.href = url;
    link.textContent = label;
    link.target = "_blank";
    link.rel = "noopener";
    links.append(link, "  ");
  }
  return links;
}

function showCaptures() {
  const jobs = (status?.queue.jobs ?? []).filter((job) => job.exam_id === exam.value);
  fillRows("scan-history", jobs.map((job) => [
    new Date(job.created_at).toLocaleTimeString(),
    [job.grading_note || job.state, job.detail].filter(Boolean).join(" · "),
    job.score_max ? `${job.score}/${job.score_max}` : "—",
    timing(job),
    evidence(job),
  ]), exam.value ? "Waiting for the first page." : "Select an exam to see scans.");
}

async function showScores() {
  const target = exam.value;
  const generation = ++resultsRequest;
  const query = target && `?exam_id=${encodeURIComponent(target)}`;
  const [scores, attempts] = target
    ? await Promise.all([
        request(`/submissions/local${query}`),
        request(`/papers/local/attempts${query}`),
      ])
    : [{ items: [] }, { items: [] }];
  if (generation !== resultsRequest) return;
  const pending = attempts.items.filter((item) => !item.submission_ref).map((item) => {
    const received = new Set(item.received_pages);
    const missing = Array.from({ length: item.page_count }, (_, index) => index + 1)
      .filter((page) => !received.has(page));
    return [
      `${item.student_code} · ${item.name}`,
      "—",
      `Waiting for pages ${missing.join(", ")}`,
      "—",
      "—",
    ];
  });
  const completed = scores.items.map((item) => [
    [item.student_code, item.student_name].filter(Boolean).join(" · ") || "Unassigned",
    item.grading_status === "pending_heavy_ai" ? "Grading…"
      : `${item.earned_points ?? item.objective_score}/${item.max_points ?? item.objective_max_score}`,
    writtenReview(item),
    timing(item),
    item.sync_status === "synced" ? "Synced" : "Queued",
  ]);
  fillRows("student-scores", [...pending, ...completed],
    target ? "Waiting for the first page." : "Select an exam to see scores.");
}

async function refreshSavedScores() {
  await Promise.all([
    showScores(),
    request("/sync/status").then((sync) => {
      const label = !sync.configured ? "Sync not configured" :
        !sync.enabled ? "Sync paused" :
        sync.open_conflicts ? "Sync needs review" :
        sync.last_error ? "Sync will retry" :
        sync.total_pending ? "Changes queued" :
        sync.last_sync_at ? "Synced" : "Waiting to sync";
      $("sync-status").textContent = label;
    }),
  ]);
}

function orientPreview() {
  if (!camera || !status) return;
  const layout = orientImage(preview, status.preview_rotation, ...camera.requested_size);
  $("camera-viewer").classList.toggle("portrait-preview", layout.aspect < 1);
  $("frame-guide").style.width = `${layout.guideWidth}%`;
  $("frame-guide").style.height = `${layout.guideHeight}%`;
  $("live-markers").replaceChildren(
    ...(status.options.enabled ? (status.markers ?? []) : []).map(({ points }) => {
      const box = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
      box.setAttribute("points", points.map((point) => rotatePoint(point, status.preview_rotation).join(",")).join(" "));
      return box;
    }),
  );
}

function showStatus(next) {
  status = next;
  const armed = next.options.enabled && !!next.options.exam_id;
  const supported = camera?.mode === "usb";
  exam.disabled = busy || armed;
  toggle.disabled = busy || (!armed && (!exam.value || !supported));
  toggle.textContent = armed ? "Pause scanning" : "Start scanning";
  previewToggle.disabled = !supported;
  $("paper-phase").textContent = armed ? (phases[next.phase] || next.phase) : "Paused";
  const validTarget = Array.from(exam.options).some((option) => option.value === next.options.exam_id);
  $("paper-guidance").textContent = !supported
    ? "Automatic capture requires the Pi’s USB camera."
    : armed && !validTarget
      ? "Pause and select the current exam version."
      : armed
        ? next.detail || "Keep all four markers visible and replace each captured page."
        : "Select a saved exam and start scanning.";
  orientPreview();
  showCaptures();
}

$("scan-controls").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!status || busy) return;
  const armed = status.options.enabled && !!status.options.exam_id;
  busy = true;
  showError("");
  showStatus(status);
  try {
    status = await request("/scanner/config", {
      enabled: !armed,
      exam_id: exam.value || null,
    });
    if (!armed) beginWarmup();
  } catch (error) {
    showError(error.message);
  } finally {
    busy = false;
    showStatus(status);
  }
});
exam.addEventListener("change", () => {
  showStatus(status);
  showScores().catch((error) => showError(error.message));
});
preview.addEventListener("load", orientPreview);
previewToggle.addEventListener("click", () => {
  const viewer = $("camera-viewer");
  viewer.hidden = !viewer.hidden;
  $("rotate-preview").hidden = viewer.hidden;
  previewToggle.textContent = viewer.hidden ? "Show live preview" : "Hide live preview";
  if (viewer.hidden) preview.removeAttribute("src");
  else preview.src = "/preview/stream";
});
$("rotate-preview").addEventListener("click", async () => {
  const button = $("rotate-preview");
  button.disabled = true;
  try {
    const updated = await request("/camera/orientation", {
      rotation: (status.preview_rotation + 90) % 360,
    });
    status.preview_rotation = updated.preview_rotation;
    orientPreview();
  } catch (error) {
    showError(error.message);
  } finally {
    button.disabled = false;
  }
});

async function initialize() {
  const [info, papers, initial] = await Promise.all([
    request("/camera/info"), request("/papers/local"), request("/scanner/status"),
  ]);
  camera = info;
  for (const paper of papers.items) exam.add(new Option(paper.title, paper.id));
  exam.value = initial.options.exam_id || "";
  if (exam.selectedIndex < 0) exam.selectedIndex = 0;
  showStatus(initial);
  beginWarmup();
  events = new EventSource("/scanner/events");
  events.onmessage = ({ data }) => {
    const next = JSON.parse(data);
    if (busy) return;
    if (next.queue.jobs[0]?.id !== status.queue.jobs[0]?.id) beginWarmup();
    if (next.options.exam_id && next.options.exam_id !== status.options.exam_id) {
      exam.value = next.options.exam_id;
      if (exam.selectedIndex < 0) exam.selectedIndex = 0;
      showScores().catch((error) => showError(error.message));
    }
    // Grading can finish while the camera remains still.
    const changed = JSON.stringify(next.queue.jobs) !== JSON.stringify(status.queue.jobs);
    if (next.version !== status.version || changed) showStatus(next);
    if (changed) showScores().catch((error) => showError(error.message));
  };
  const refresh = () => refreshSavedScores().catch((error) => showError(error.message));
  timer = setInterval(refresh, 4000);
  await refresh();
}
window.addEventListener("pagehide", () => {
  events?.close();
  clearInterval(timer);
  clearTimeout(prepareTimer);
  preview.removeAttribute("src");
});
$("written-settings").onclick = async () => {
  const target = exam.value;
  if (!target) return showError("Select an exam first.");
  const path = "/exams/local/" + encodeURIComponent(target) + "/written";
  const dialog = $("rubric-dialog");
  try {
    const data = await request(path);
    if (!data.questions.length) return showError("This exam has no written questions.");
    $("rubric-info").textContent = (Object.keys(data.references).length ? "Enabled" : "Disabled")
      + " · " + data.pending + " queued · " + data.retrying + " retrying. "
      + "AI prepares while you scan the pages in order.";
    const fields = $("rubric-fields");
    fields.replaceChildren();
    for (const q of data.questions) {
      const label = document.createElement("label");
      label.textContent = q.id + " · " + q.prompt;
      const input = document.createElement("textarea");
      input.name = q.id;
      input.required = true;
      input.maxLength = 4000;
      input.rows = 3;
      input.style.width = "100%";
      input.value = data.references[q.id]?.model_answer || "";
      label.append(input);
      const rubric = data.references[q.id];
      if (rubric?.required_keywords?.length) {
        const info = document.createElement("small");
        info.textContent = "Graded against the model answer. Feedback terms include "
          + rubric.required_keywords.join(", ");
        label.append(info);
      }
      fields.append(label);
      const box = document.createElement("div");
      box.innerHTML = '<strong>Grading criteria</strong><p>Optional. Half the score comes from your model answer and half from the weighted ideas.</p><div></div><button type="button">+ Add criterion</button>';
      const rules = box.querySelector("div");
      const add = box.querySelector("button");
      const insert = (description = "", weight = 1) => {
        if (rules.children.length >= 10) return;
        const row = document.createElement("div");
        row.style.cssText = "display:flex;align-items:end;gap:8px;flex-wrap:wrap;margin:8px 0";
        row.innerHTML = '<label style="flex:1">Expected idea<input style="width:100%" required maxlength="400"></label><label>Weight<input style="width:70px" type="number" step="any" min="0.01" max="100" required></label><button type="button">Remove</button>';
        const [idea, points] = row.querySelectorAll("input");
        idea.value = description;
        points.value = weight;
        row.querySelector("button").onclick = () => { row.remove(); add.disabled = false; };
        rules.append(row);
        add.disabled = rules.children.length >= 10;
      };
      for (const criterion of rubric?.criteria ?? []) insert(criterion.description, criterion.weight);
      add.onclick = () => insert();
      input.criteria = () => Array.from(rules.children, row => {
        const [idea, weight] = row.querySelectorAll("input");
        return {description: idea.value.trim(), weight: Number(weight.value)};
      });
      fields.append(box);
    }
    const save = async (refs) => {
      try {
        await request(path, refs);
        beginWarmup();
        dialog.close();
        $("scan-error").hidden = true;
        $("written-settings").textContent = Object.keys(refs).length
          ? "Automatic written grading · Enabled" : "Automatic written grading · Disabled";
      } catch (error) { dialog.close(); showError(error.message); }
    };
    $("rubric-form").onsubmit = (e) => {
      e.preventDefault();
      save(Object.fromEntries(Array.from(new FormData(e.target), ([id, value]) =>
        [id, { ...data.references[id], model_answer: value.trim(), criteria: e.target.elements.namedItem(id).criteria() }])));
    };
    $("rubric-close").onclick = () => dialog.close();
    $("rubric-disable").onclick = () => save({});
    dialog.showModal();
  } catch (error) { showError(error.message); }
};
exam.addEventListener("change", () => { $("written-settings").textContent = "Automatic written grading"; });
exam.addEventListener("change", beginWarmup);
document.addEventListener("visibilitychange", beginWarmup);
initialize().catch((error) => showError(error.message));
