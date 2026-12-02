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

async function request(path, data) {
  const response = await fetch(path, {
    cache: "no-store",
    signal: AbortSignal.timeout(10000),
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

function gradingTime(ms) {
  if (!Number.isFinite(ms)) return "—";
  if (ms > 0 && ms < 1) return "<0.001 s";
  return `${(ms / 1000).toFixed(3)} s`;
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
    gradingTime(job.grading_ms),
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
    `${item.objective_score}/${item.objective_max_score}`,
    gradingStates[item.grading_status] || item.grading_status,
    gradingTime(item.grading_ms),
    item.sync_status === "synced" ? "Synced" : "Queued",
  ]);
  fillRows("student-scores", [...pending, ...completed],
    target ? "Waiting for the first page." : "Select an exam to see scores.");
}

async function refreshSavedScores() {
  await Promise.all([
    showScores(),
    request("/sync/status").then((sync) => {
      const label = !sync.configured ? "Supabase setup required" :
        !sync.enabled ? "Supabase sync paused" :
        sync.open_conflicts ? "Sync needs review" :
        sync.last_error ? "Sync will retry" :
        sync.total_pending ? "Changes queued for Supabase" :
        sync.last_sync_at ? "Supabase up to date" : "Waiting for Supabase";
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
  events = new EventSource("/scanner/events");
  events.onmessage = ({ data }) => {
    const next = JSON.parse(data);
    if (busy) return;
    if (next.options.exam_id && next.options.exam_id !== status.options.exam_id) {
      exam.value = next.options.exam_id;
      if (exam.selectedIndex < 0) exam.selectedIndex = 0;
      showScores().catch((error) => showError(error.message));
    }
    if (next.version !== status.version) showStatus(next);
  };
  const refresh = () => refreshSavedScores().catch((error) => showError(error.message));
  timer = setInterval(refresh, 4000);
  await refresh();
}
window.addEventListener("pagehide", () => {
  events?.close();
  clearInterval(timer);
  preview.removeAttribute("src");
});
initialize().catch((error) => showError(error.message));
