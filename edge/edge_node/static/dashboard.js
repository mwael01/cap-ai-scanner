/* Local assets only. Preview requests and operator actions share one queue. */
"use strict";
const $ = (id) => document.getElementById(id);
let live = false,
  busy = false,
  previewTask = null,
  objectUrl = null,
  session = null,
  latestTest = null,
  showingLive = true;
let cameraMode = "usb";
const notice = (message, error = false) => {
  $("notice").textContent = message;
  $("notice").classList.toggle("error", error);
};
const sampleQuery = () =>
  cameraMode === "mock"
    ? `?sample=${encodeURIComponent($("sample").value || "demo-perfect")}`
    : "";
async function request(url, method = "GET", data) {
  const response = await fetch(url, {
    method,
    cache: "no-store",
    headers: data === undefined ? {} : { "Content-Type": "application/json" },
    body: data === undefined ? undefined : JSON.stringify(data),
    signal: AbortSignal.timeout(120000),
  });
  const result = await response.json();
  if (!response.ok)
    throw new Error(
      typeof result.detail === "string"
        ? result.detail
        : JSON.stringify(result.detail || result),
    );
  return result;
}
function setSessionControls() {
  const solved = !!session?.result,
    count = session?.samples.length || 0;
  $("collect").disabled =
    busy || !session || solved || count >= 24 || cameraMode === "mock";
  $("solve").disabled = busy || !session || solved || count < 8;
  $("activate").disabled = busy || !solved;
}
function setBusy(value) {
  busy = value;
  for (const id of [
    "test",
    "start-session",
    "refresh-history",
    "preview-toggle",
    "sample",
    "distance",
    "columns",
    "rows",
    "square-mm",
  ])
    $(id).disabled = value;
  setSessionControls();
}
async function action(fn) {
  if (busy) return;
  setBusy(true);
  try {
    if (previewTask) await previewTask;
    await fn();
  } catch (error) {
    notice(error.message, true);
  } finally {
    setBusy(false);
  }
}
function showImage(url, label) {
  $("preview").src = url;
  $("preview").hidden = false;
  $("preview-empty").hidden = true;
  $("frame-guide").hidden = !showingLive;
  $("preview-status").textContent = label;
}
async function previewFrame() {
  if (!live || busy || !showingLive || document.hidden) return;
  try {
    const response = await fetch(`/preview${sampleQuery()}`, {
      cache: "no-store",
      signal: AbortSignal.timeout(65000),
    });
    if (response.status === 503 && response.headers.has("Retry-After")) {
      $("preview-status").textContent =
        "CAMERA BUSY · WAITING FOR NEXT PREVIEW";
      return;
    }
    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.detail || "Camera preview unavailable.");
    }
    const blob = await response.blob();
    if (!showingLive || !live) return;
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl = URL.createObjectURL(blob);
    showImage(
      objectUrl,
      cameraMode === "mock"
        ? "DEMO PREVIEW · DISK IMAGE"
        : "LIVE ALIGNMENT · LOW-RATE PREVIEW",
    );
    $("connection").textContent =
      cameraMode === "mock" ? "Demo camera" : "Camera connected";
    $("connection").className = "pill good";
  } catch (error) {
    live = false;
    $("preview-toggle").textContent = "Retry preview";
    $("preview-status").textContent = "CAMERA UNAVAILABLE";
    $("connection").textContent = "Camera unavailable";
    $("connection").className = "pill bad";
    notice(error.message, true);
  }
}
async function previewLoop() {
  previewTask = previewFrame();
  await previewTask;
  previewTask = null;
  window.setTimeout(previewLoop, 1000);
}
$("preview-toggle").addEventListener("click", () => {
  live = !live;
  showingLive = true;
  $("preview-toggle").textContent = live ? "Pause preview" : "Start preview";
  if (!live) $("preview-status").textContent = "PREVIEW PAUSED";
});
$("show-live").addEventListener("click", () => {
  showingLive = true;
  live = true;
  $("preview-toggle").textContent = "Pause preview";
});
$("show-overlay").addEventListener("click", () => {
  if (latestTest) {
    showingLive = false;
    showImage(latestTest.annotated_url, "SAVED TEST · MARKER OVERLAY");
  }
});
function displayTest(test) {
  latestTest = test;
  const q = test.quality;
  $("quality-state").textContent = q.accepted
    ? "Quality passed"
    : "Needs adjustment";
  $("quality-state").className = `pill ${q.accepted ? "good" : "bad"}`;
  $("sharpness").textContent = q.sharpness.toFixed(1);
  $("brightness").textContent =
    q.brightness === null ? "N/A" : q.brightness.toFixed(1);
  $("lighting").textContent =
    q.illumination_cv === null
      ? "N/A"
      : `${(q.illumination_cv * 100).toFixed(1)}%`;
  $("sharpness-threshold").textContent =
    `Target ≥ ${q.thresholds.min_sharpness} · ${q.analysis_width}×${q.analysis_height} analysis`;
  $("brightness-threshold").textContent =
    `Paper patches · target ≥ ${q.thresholds.min_brightness}`;
  $("lighting-threshold").textContent =
    `Page variation · target < ${(q.thresholds.max_illumination_cv * 100).toFixed(0)}%`;
  [...$("markers").children].forEach((element, id) => {
    const found = q.detected_marker_ids.includes(id);
    element.textContent = `${id} · ${found ? "found" : "missing"}`;
    element.className = found ? "found" : "";
  });
  $("marker-status").textContent = q.marker_geometry_valid
    ? "All four markers form a valid page."
    : "Check marker visibility, order, and duplicate IDs. Page lighting requires valid markers.";
  test.frame_luminance_grid.flat().forEach((value, i) => {
    const cell = $("light-grid").children[i];
    cell.textContent = Math.round(value);
    cell.style.background = `rgb(${value},${value},${value})`;
    cell.style.color = value > 140 ? "#22342f" : "#f5f7f2";
  });
  $("capture-ms").textContent = `${test.capture_ms.toFixed(0)} ms`;
  $("total-ms").textContent =
    test.total_ms === undefined
      ? "See saved report"
      : `${test.total_ms.toFixed(0)} ms`;
  $("resolution").textContent =
    `${test.width} × ${test.height} · actual capture`;
  $("raw-link").href = test.raw_url;
  $("report-link").href = `/calibration/evidence/${test.id}/test.json`;
  $("test-image-controls").hidden = false;
  showingLive = false;
  showImage(test.annotated_url, "SAVED TEST · MARKER OVERLAY");
  notice(
    q.accepted
      ? "Quality checks passed. Original image, overlay, and measurements saved locally."
      : `Test saved. ${q.guidance.join(" ")}`,
  );
}
$("test").addEventListener("click", () =>
  action(async () => {
    const input = $("distance");
    if (!input.reportValidity()) return;
    notice(
      "Capturing the full frame and measuring focus, markers, and lighting…",
    );
    const test = await request(`/camera/test${sampleQuery()}`, "POST", {
      distance_cm: input.value === "" ? null : Number(input.value),
    });
    displayTest(test);
    await history();
  }),
);
function board() {
  return {
    columns: Number($("columns").value),
    rows: Number($("rows").value),
    square_mm: Number($("square-mm").value),
  };
}
$("board-form").addEventListener("input", () => {
  $("print-board").href = `/calibration/board?${new URLSearchParams(board())}`;
});
function rememberSession(id) {
  try {
    localStorage.setItem("cap-camera-session", id);
  } catch {
    /* Private browsers may disable storage. */
  }
}
function renderSession(value) {
  session = value;
  const count = value.samples.length;
  $("sample-count").textContent = `${count} / 24`;
  $("sample-progress").value = count;
  $("session-state").textContent = value.result
    ? "Calibration solved. Inspect the comparison before activating."
    : `${count} views collected. ${count < 8 ? `${8 - count} more required before solving.` : "Ready to solve; 12–20 varied views recommended."}`;
  $("sample-thumbnails").replaceChildren();
  for (const sample of value.samples) {
    const a = document.createElement("a"),
      img = document.createElement("img");
    a.href = `/calibration/evidence/${value.id}/${sample.id}-corners.jpg`;
    a.target = "_blank";
    a.rel = "noopener";
    img.src = a.href;
    img.alt = `Detected checkerboard corners, view ${sample.id}`;
    img.loading = "lazy";
    a.append(img);
    $("sample-thumbnails").append(a);
  }
  $("calibration-result").hidden = !value.result;
  if (value.result) {
    const result = value.result;
    $("rms-result").textContent =
      `RMS reprojection error: ${result.rms_px.toFixed(3)} px · ${result.target_met ? "< 0.35 px target met" : "0.35 px target not met; improve views for exhibition evidence"}`;
    $("per-view-errors").textContent =
      `Per-view RMS (px): ${result.per_view_rms_px.join(", ")}`;
    $("before").src = `/calibration/evidence/${value.id}/sample-01-raw.jpg`;
    $("after").src = `/calibration/evidence/${value.id}/corrected.jpg`;
    $("lens-json").href = `/calibration/evidence/${value.id}/lens.json`;
  }
  rememberSession(value.id);
  setSessionControls();
}
$("board-form").addEventListener("submit", (event) => {
  event.preventDefault();
  action(async () => {
    renderSession(await request("/calibration/sessions", "POST", board()));
    notice(
      "Session created. Show the printed checkerboard and collect a view, then move or tilt it.",
    );
  });
});
$("collect").addEventListener("click", () =>
  action(async () => {
    notice("Looking for checkerboard corners…");
    renderSession(
      await request(`/calibration/sessions/${session.id}/samples`, "POST"),
    );
    notice(
      "View saved. Move or tilt the board before collecting the next view.",
    );
  }),
);
$("solve").addEventListener("click", () =>
  action(async () => {
    notice("Solving lens intrinsics from collected views…");
    renderSession(
      await request(`/calibration/sessions/${session.id}/solve`, "POST"),
    );
    notice(
      "Calibration solved and evidence saved. Inspect the images and reprojection error before activating.",
    );
  }),
);
$("activate").addEventListener("click", () =>
  action(async () => {
    await request(`/calibration/sessions/${session.id}/activate`, "POST");
    $("active-lens").textContent = "Profile active for grading";
    $("active-lens").className = "pill good";
    notice(
      "Calibration activated. Future grades use this profile; earlier reports and images are preserved.",
    );
  }),
);
function chart(tests) {
  const svg = $("focus-chart"),
    ns = "http://www.w3.org/2000/svg";
  svg.replaceChildren();
  function element(name, attributes, label) {
    const node = document.createElementNS(ns, name);
    Object.entries(attributes).forEach(([key, value]) =>
      node.setAttribute(key, value),
    );
    if (label !== undefined) node.textContent = label;
    svg.append(node);
    return node;
  }
  const points = tests
    .filter((t) => t.distance_cm !== null)
    .sort((a, b) => a.distance_cm - b.distance_cm);
  const enough = new Set(points.map((t) => t.distance_cm)).size >= 2;
  $("chart-empty").hidden = enough;
  element("path", { d: "M60 15V195H540", stroke: "#aebfb0", fill: "none" });
  element("text", { x: 240, y: 233 }, "Stand distance (cm)");
  element(
    "text",
    { x: 15, y: 150, transform: "rotate(-90 15 150)" },
    "Sharpness (variance)",
  );
  if (!points.length) return;
  const minX = Math.min(...points.map((t) => t.distance_cm)),
    maxX = Math.max(minX + 1, ...points.map((t) => t.distance_cm));
  const maxY = Math.max(1, ...points.map((t) => t.quality.sharpness)) * 1.1;
  const x = (t) => 60 + ((t.distance_cm - minX) / (maxX - minX)) * 480;
  const y = (t) => 195 - (t.quality.sharpness / maxY) * 175;
  for (let i = 0; i <= 4; i++) {
    const cy = 195 - i * 43.75;
    element("path", { d: `M60 ${cy}H540`, stroke: "#d6dfd5" });
    element(
      "text",
      { x: 53, y: cy + 4, "text-anchor": "end" },
      Math.round((maxY * i) / 4),
    );
  }
  element("text", { x: 60, y: 214 }, minX);
  element("text", { x: 540, y: 214, "text-anchor": "end" }, maxX);
  if (enough)
    element("polyline", {
      points: points.map((t) => `${x(t)},${y(t)}`).join(" "),
      fill: "none",
      stroke: "#235e43",
      "stroke-width": 2,
    });
  for (const point of points) {
    const dot = element("circle", {
      cx: x(point),
      cy: y(point),
      r: 4,
      fill: "#235e43",
    });
    const title = document.createElementNS(ns, "title");
    title.textContent = `${point.distance_cm} cm: ${point.quality.sharpness} variance (${point.camera_mode})`;
    dot.append(title);
  }
}
async function history() {
  const { tests } = await request("/calibration/tests");
  const body = $("history");
  body.replaceChildren();
  if (!tests.length) {
    const row = body.insertRow();
    const cell = row.insertCell();
    cell.colSpan = 5;
    cell.textContent = "No saved tests yet.";
  }
  for (const test of tests) {
    const row = body.insertRow();
    for (const text of [
      new Date(test.captured_at).toLocaleString(),
      test.distance_cm === null ? "—" : `${test.distance_cm} cm`,
      test.quality.sharpness.toFixed(1),
      `${test.camera_mode === "mock" ? "Demo · " : ""}${test.quality.accepted ? "Passed" : "Adjust"}`,
    ])
      row.insertCell().textContent = text;
    const link = document.createElement("a");
    link.href = `/calibration/evidence/${test.id}/test.json`;
    link.textContent = "JSON ↗";
    link.target = "_blank";
    link.rel = "noopener";
    row.insertCell().append(link);
  }
  // Keep demo and different cameras/resolutions out of the current sensor curve.
  const source =
    tests.find((t) => t.id === latestTest?.id) ||
    tests.find((t) => t.source === $("source").dataset.source);
  chart(
    source
      ? tests.filter(
          (t) =>
            t.source === source.source &&
            t.width === source.width &&
            t.height === source.height,
        )
      : [],
  );
}
$("refresh-history").addEventListener("click", () => action(history));
async function initialize() {
  await action(async () => {
    const info = await request("/camera/info");
    cameraMode = info.mode;
    $("source").textContent = info.source;
    $("source").dataset.source = info.source;
    $("sample-field").hidden = cameraMode !== "mock";
    $("active-lens").textContent = info.calibration_override
      ? "Configured intrinsics override"
      : info.active_calibration
        ? "Saved lens profile configured"
        : "No active lens profile";
    const healthResponse = await fetch("/health", { cache: "no-store" });
    const health = await healthResponse.json();
    for (const sample of health.available_samples) {
      const option = document.createElement("option");
      option.value = sample.id;
      option.textContent = sample.label;
      $("sample").append(option);
    }
    if (health.default_sample) $("sample").value = health.default_sample;
    $("connection").textContent =
      cameraMode === "mock" ? "Demo camera" : "Camera not yet tested";
    $("telemetry").textContent =
      `${health.device} · ${health.architecture} · ${health.ram_used_mb ?? "—"} MB RAM used · ${health.cpu_temp_c ?? "—"} °C`;
    notice(
      cameraMode === "mock"
        ? "Demo mode: images are loaded from disk. Timings and measurements do not verify physical camera performance."
        : `Ready to test ${info.source}. Requested ${info.requested_size.join(" × ")} pixels; the actual resolution is reported after capture.`,
    );
    await history();
    let saved;
    try {
      saved = localStorage.getItem("cap-camera-session");
    } catch {
      /* Optional storage. */
    }
    if (saved && /^[a-f0-9]{32}$/.test(saved)) {
      try {
        renderSession(await request(`/calibration/sessions/${saved}`));
      } catch {
        /* A session may belong to a different server. */
      }
    }
  });
  previewLoop();
}
window.addEventListener("pagehide", () => {
  live = false;
  if (objectUrl) URL.revokeObjectURL(objectUrl);
});
initialize();
