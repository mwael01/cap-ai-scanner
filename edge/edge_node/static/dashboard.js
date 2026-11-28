/* Local assets only. Preview requests and operator actions share one queue. */
"use strict";
import { orientImage, rotateGrid } from "./camera-view.js";
import { initRosterWorkspace } from "./roster-workspace.js";
const $ = (id) => document.getElementById(id);
let live = false,
  busy = false,
  previewTask = null,
  objectUrl = null,
  session = null,
  latestTest = null,
  showingLive = true;
let cameraMode = "usb";
let previewRotation = 90,
  sensorAspect = 1920 / 1080;
let scannerOptions = { enabled: false, exam_id: null },
  scannerEvents = null;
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
    "auto-toggle",
    "auto-exam",
    "preview-rotation",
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
  $("preview").onload = $("preview").onerror = null;
  $("preview").src = url;
  $("preview").hidden = false;
  $("preview-empty").hidden = true;
  $("frame-guide").hidden = !showingLive;
  $("preview-status").textContent = label;
  applyPreviewLayout();
}
function applyPreviewLayout() {
  const image = $("preview"),
    viewer = $("camera-viewer");
  const rotation = showingLive
    ? previewRotation
    : (latestTest?.display_rotation ?? latestTest?.preview_rotation ?? 0);
  const geometry = orientImage(image, rotation, sensorAspect, 1);
  viewer.classList.toggle("portrait-preview", geometry.aspect < 1);
  $("frame-guide").style.width = `${geometry.guideWidth}%`;
  $("frame-guide").style.height = `${geometry.guideHeight}%`;
}
function setPreviewOrientation(rotation) {
  previewRotation = rotation ?? 0;
  if (document.activeElement !== $("preview-rotation"))
    $("preview-rotation").value = String(previewRotation);
  applyPreviewLayout();
}
$("preview").addEventListener("load", applyPreviewLayout);
$("preview-rotation").addEventListener("change", () =>
  action(async () => {
    const result = await request("/camera/orientation", "POST", {
      rotation: Number($("preview-rotation").value),
    });
    setPreviewOrientation(result.preview_rotation);
    notice(
      "Preview orientation saved. Native captures and lens calibration keep their original sensor coordinates.",
    );
  }),
);
async function previewFrame() {
  if (cameraMode === "usb" || !live || busy || !showingLive || document.hidden)
    return;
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
  if (cameraMode === "usb") setLiveStream();
  if (!live) $("preview-status").textContent = "PREVIEW PAUSED";
});
$("show-live").addEventListener("click", () => {
  showingLive = true;
  live = true;
  $("preview-toggle").textContent = "Pause preview";
  if (cameraMode === "usb") setLiveStream();
});
function setLiveStream() {
  const image = $("preview");
  if (live && showingLive && !document.hidden) {
    showImage(
      `/preview/stream?session=${Date.now()}`,
      "CONNECTING TO LIVE STREAM",
    );
    image.onload = () => {
      $("preview-status").textContent = "LIVE MJPEG · SHARED CAMERA";
      $("connection").textContent = "Camera connected";
      $("connection").className = "pill good";
    };
    image.onerror = () => {
      if (!live || !showingLive || document.hidden) return;
      $("preview-status").textContent = "STREAM UNAVAILABLE · RETRY PREVIEW";
      live = false;
      $("preview-toggle").textContent = "Retry preview";
    };
  } else {
    // Freeze in the browser; no extra Pi snapshot or camera reopen is needed.
    image.onload = image.onerror = null;
    if (image.naturalWidth) {
      const canvas = document.createElement("canvas");
      canvas.width = image.naturalWidth;
      canvas.height = image.naturalHeight;
      canvas.getContext("2d").drawImage(image, 0, 0);
      image.src = canvas.toDataURL("image/jpeg", 0.8);
    } else image.removeAttribute("src");
  }
}
document.addEventListener("visibilitychange", () => {
  if (cameraMode === "usb") setLiveStream();
});
$("show-overlay").addEventListener("click", () => {
  if (latestTest) {
    showingLive = false;
    showImage(
      latestTest.annotated_url,
      latestTest.overlay_label
        ? "SAVED CAPTURE"
        : "SAVED TEST · MARKER OVERLAY",
    );
  }
});
function displayTest(test, showOverlay = true) {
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
  rotateGrid(test.frame_luminance_grid || [], test.preview_rotation ?? 0)
    .flat()
    .forEach((value, i) => {
      const cell = $("light-grid").children[i];
      cell.textContent = Math.round(value);
      cell.style.background = `rgb(${value},${value},${value})`;
      cell.style.color = value > 140 ? "#22342f" : "#f5f7f2";
    });
  if (!test.frame_luminance_grid) {
    for (const cell of $("light-grid").children) {
      cell.textContent = "—";
      cell.style.background = "";
      cell.style.color = "";
    }
  }
  $("capture-ms").textContent =
    test.timing_scope === "background_processing"
      ? "Stream frame"
      : `${test.capture_ms.toFixed(0)} ms`;
  $("total-ms").textContent =
    test.total_ms === undefined
      ? "See saved report"
      : `${test.total_ms.toFixed(0)} ms`;
  $("resolution").textContent =
    `${test.width} × ${test.height} · actual capture`;
  $("raw-link").href = test.raw_url;
  $("report-link").href =
    test.report_url || `/calibration/evidence/${test.id}/test.json`;
  $("test-image-controls").hidden = false;
  $("show-overlay").textContent = test.overlay_label || "Marker overlay";
  if (showOverlay) {
    showingLive = false;
    showImage(test.annotated_url, "SAVED TEST · MARKER OVERLAY");
  }
  notice(
    q.accepted
      ? test.timing_scope === "background_processing"
        ? "Background analysis complete. Original capture and report saved locally."
        : "Quality checks passed. Original image, overlay, and measurements saved locally."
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
    a.className = "camera-frame";
    img.src = a.href;
    img.alt = `Detected checkerboard corners, view ${sample.id}`;
    img.loading = "lazy";
    a.append(img);
    $("sample-thumbnails").append(a);
    orientCalibrationImage(
      img,
      sample.preview_rotation ?? value.preview_rotation ?? 0,
      value.image_size,
    );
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
    const rotation =
      result.preview_rotation ??
      value.samples[0]?.preview_rotation ??
      value.preview_rotation ??
      0;
    orientCalibrationImage($("before"), rotation, value.image_size);
    orientCalibrationImage($("after"), rotation, value.image_size);
    $("lens-json").href = `/calibration/evidence/${value.id}/lens.json`;
  }
  rememberSession(value.id);
  setSessionControls();
}
function orientCalibrationImage(image, rotation, size) {
  const layout = () =>
    orientImage(image, rotation, ...(size || [sensorAspect, 1]));
  image.onload = layout;
  layout();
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
const phases = {
  paused: "Automatic capture paused",
  waiting_for_paper: "Waiting for paper",
  moving: "Motion detected · hold still",
  hold_still: "Paper found · hold still",
  confirming_markers: "Confirming ArUco corners",
  markers_missing: "Four markers required",
  remove_paper: "Captured · remove this sheet",
  queue_full: "Queue full",
  unavailable: "Scanner needs attention",
};
function renderScanner(data) {
  setPreviewOrientation(data.preview_rotation);
  scannerOptions = data.options;
  $("auto-toggle").textContent = data.options.enabled
    ? "Pause automatic capture"
    : "Start automatic capture";
  $("paper-phase").textContent = phases[data.phase] || data.phase;
  $("paper-guidance").textContent =
    data.detail ||
    (data.options.enabled
      ? "Insert one sheet with all four ArUco markers. Only movement and a small paper thumbnail are checked while waiting."
      : "Live preview stays available while automatic capture is paused.");
  if (document.activeElement !== $("auto-exam"))
    $("auto-exam").value = data.options.exam_id || "";
  const stream = data.stream;
  $("stream-health").textContent = stream
    ? `${stream.fps} camera frames/s · ${stream.viewers} preview viewer(s) · ${Object.values(data.queue.counts).reduce((a, b) => a + b, 0)} saved capture(s)`
    : "Automatic capture requires USB mode";
  $("exposure-status").textContent =
    stream?.exposure_lock_supported === false
      ? "This webcam does not support exposure lock. The camera now stays open, but firmware may still adjust exposure; use steady lighting."
      : stream?.exposure_lock_supported
        ? "Camera accepted the manual exposure setting."
        : "Exposure capabilities appear when the camera starts.";
  const tbody = $("queue-history");
  tbody.replaceChildren();
  if (!data.queue.jobs.length) {
    const td = tbody.insertRow().insertCell();
    td.colSpan = 4;
    td.textContent = "No queued captures yet.";
  }
  for (const job of data.queue.jobs) {
    const row = tbody.insertRow();
    for (const value of [
      new Date(job.created_at).toLocaleString(),
      job.state,
      job.score ?? "—",
    ])
      row.insertCell().textContent = value;
    const cell = row.insertCell();
    const inspect = document.createElement("button");
    inspect.type = "button";
    inspect.textContent = "Inspect";
    inspect.addEventListener("click", () =>
      action(async () => {
        const saved = await request(job.report_url),
          report = saved.result;
        if (!report?.quality) {
          notice(saved.detail || "This capture is still waiting for analysis.");
          return;
        }
        displayTest(
          {
            ...report,
            id: saved.id,
            raw_url: saved.raw_url,
            report_url: job.report_url,
            annotated_url: report.images?.annotated || saved.raw_url,
            overlay_label: report.images?.annotated
              ? "Annotated result"
              : "Captured frame",
            display_rotation: report.images?.annotated
              ? (report.image_rotations?.annotated ?? 0)
              : saved.metadata.preview_rotation || 0,
            preview_rotation: saved.metadata.preview_rotation ?? 0,
          },
          false,
        );
        $("diagnostics-heading").scrollIntoView({
          behavior: "smooth",
          block: "start",
        });
      }),
    );
    cell.append(inspect, document.createTextNode(" "));
    for (const [label, url] of [
      ["Original ↗", job.raw_url],
      ["Report ↗", job.report_url],
    ]) {
      const a = document.createElement("a");
      a.textContent = label;
      a.href = url;
      a.target = "_blank";
      a.rel = "noopener";
      cell.append(a, document.createTextNode("  "));
    }
    if (job.detail) row.title = job.detail;
  }
}
$("auto-toggle").addEventListener("click", () =>
  action(async () => {
    renderScanner(
      await request("/scanner/config", "POST", {
        enabled: !scannerOptions.enabled,
        exam_id: $("auto-exam").value || null,
      }),
    );
  }),
);
$("auto-exam").addEventListener("change", () =>
  action(async () => {
    renderScanner(
      await request("/scanner/config", "POST", {
        enabled: scannerOptions.enabled,
        exam_id: $("auto-exam").value || null,
      }),
    );
  }),
);
function renderPeripherals(data) {
  const ind = data.indicators || {};
  const disp = data.display || {};
  const light = data.lighting || {};
  $("ind-pill").textContent = ind.available
    ? `${ind.mode} · ${ind.state}`
    : `${ind.mode || "disabled"}`;
  $("ind-pill").classList.toggle("good", !!ind.available);
  $("ind-meta").textContent =
    `BCM${ind.pins_bcm?.buzzer ?? 23} buzzer (${ind.buzzer_type ?? "active"}) · BCM${ind.pins_bcm?.green_led ?? 24} green · BCM${ind.pins_bcm?.red_led ?? 25} red`;

  $("disp-pill").textContent = disp.driver_available
    ? `${disp.mode} · ${disp.current_screen}`
    : `${disp.mode || "disabled"}`;
  $("disp-pill").classList.toggle("good", !!disp.driver_available);
  $("disp-meta").textContent =
    `ST7789 SPI · renders: ${disp.render_count ?? 0} · last: ${disp.last_render_ms ?? "—"} ms`;

  $("light-pill").textContent = light.available
    ? `${light.mode} · ${light.on ? "ON" : "OFF"}`
    : `${light.mode || "disabled"}`;
  $("light-pill").classList.toggle("good", !!light.available);
  const lightHolders = Array.isArray(light.holders) && light.holders.length
    ? ` · active: ${light.holders.map((h) => h.split(":")[0]).join(", ")}`
    : "";
  $("light-meta").textContent =
    `BCM${light.pin_bcm ?? 12} scan box lighting · warmup: ${light.warmup_ms ?? 80} ms${lightHolders}`;

  $("peripherals-log").textContent = JSON.stringify(data, null, 2);
}
$("peripherals-refresh").addEventListener("click", () =>
  action(async () => {
    renderPeripherals(await request("/peripherals/status"));
  }),
);
$("peripherals-test-all").addEventListener("click", () =>
  action(async () => {
    renderPeripherals(
      await request("/peripherals/test", "POST", { target: "all" }),
    );
    notice("Triggered peripheral test across buzzer, LEDs, display, and lighting.");
  }),
);
for (const button of document.querySelectorAll("button[data-periph]")) {
  button.addEventListener("click", () =>
    action(async () => {
      const target = button.dataset.periph;
      const state = button.dataset.state;
      renderPeripherals(
        await request("/peripherals/test", "POST", { target, state }),
      );
      notice(`Peripheral test: ${target} -> ${state}`);
    }),
  );
}
function renderSync(status, conflictsData) {
  const configured = !!status.configured;
  $("sync-pill").textContent = configured
    ? status.enabled
      ? "Configured · Auto ON"
      : "Configured · Manual"
    : "Not configured";
  $("sync-pill").classList.toggle("good", configured);
  $("sync-meta").textContent = configured
    ? `Bucket: ${status.bucket || "exam-scans"} · interval: ${status.interval_s ?? 30}s · last sync: ${status.last_sync_at || "never"}`
    : "Set SUPABASE_URL and SUPABASE_ANON_KEY in edge/.env to enable cloud sync.";

  const totalPending = status.total_pending ?? 0;
  $("sync-pending-pill").textContent = `${totalPending} pending`;
  $("sync-pending-pill").classList.toggle("good", totalPending === 0);
  const counts = status.pending_counts || {};
  const breakdown = Object.entries(counts)
    .filter(([, n]) => n > 0)
    .map(([k, n]) => `${k}: ${n}`)
    .join(" · ");
  $("sync-pending-meta").textContent =
    breakdown || "All local records and images are synced.";

  const openCount = status.open_conflicts ?? conflictsData?.count ?? 0;
  $("sync-conflicts-pill").textContent = `${openCount} open`;
  $("sync-conflicts-pill").classList.toggle("good", openCount === 0);
  $("sync-conflicts-meta").textContent =
    openCount === 0
      ? "No unresolved sync conflicts."
      : `${openCount} conflict(s) require teacher resolution.`;

  const list = $("sync-conflicts-list");
  list.replaceChildren();
  const items = conflictsData?.items || [];
  list.hidden = items.length === 0;
  for (const item of items) {
    const card = document.createElement("article");
    card.className = "conflict-card";
    const head = document.createElement("div");
    head.className = "card-head";
    const title = document.createElement("strong");
    title.textContent = `${item.table_name} · ${item.conflict_type} (${item.entity_id.slice(0, 8)}…)`;
    const tools = document.createElement("div");
    tools.className = "toolbar";
    for (const [choice, label] of [
      ["local", "Keep local"],
      ["remote", "Keep remote"],
    ]) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = label;
      btn.addEventListener("click", () =>
        action(async () => {
          await request(`/sync/conflicts/${item.id}/resolve`, "POST", {
            choice,
          });
          await refreshSync();
          notice(`Resolved ${item.table_name} conflict using ${choice} data.`);
        }),
      );
      tools.append(btn);
    }
    head.append(title, tools);
    const diff = document.createElement("div");
    diff.className = "conflict-diff";
    for (const [heading, payload] of [
      ["Local", item.local_data],
      ["Remote", item.remote_data],
    ]) {
      const col = document.createElement("div");
      const lbl = document.createElement("strong");
      lbl.textContent = heading;
      const pre = document.createElement("pre");
      pre.textContent = JSON.stringify(payload, null, 2);
      col.append(lbl, pre);
      diff.append(col);
    }
    card.append(head, diff);
    list.append(card);
  }
  $("sync-log").textContent = JSON.stringify(status, null, 2);
}
async function refreshSync() {
  const [status, conflicts] = await Promise.all([
    request("/sync/status"),
    request("/sync/conflicts?status=open"),
  ]);
  renderSync(status, conflicts);
}
$("sync-refresh").addEventListener("click", () =>
  action(async () => {
    await refreshSync();
    notice("Refreshed Supabase sync status.");
  }),
);
$("sync-run").addEventListener("click", () =>
  action(async () => {
    $("sync-run").disabled = true;
    try {
      const response = await fetch("/sync/run", {
        method: "POST",
        cache: "no-store",
        signal: AbortSignal.timeout(120000),
      });
      const result = await response.json();
      const conflicts = await request("/sync/conflicts?status=open");
      renderSync(result, conflicts);
      $("sync-log").textContent = JSON.stringify(result, null, 2);
      if (!response.ok || !result.ok) {
        notice(result.error || "Supabase sync failed.", true);
      } else {
        notice(
          `Sync complete: pushed ${result.pushed ?? 0}, uploaded ${result.images_uploaded ?? 0} image(s).`,
        );
      }
    } finally {
      $("sync-run").disabled = false;
    }
  }),
);
async function initialize() {
  await action(async () => {
    const info = await request("/camera/info");
    cameraMode = info.mode;
    sensorAspect = info.requested_size[0] / info.requested_size[1];
    $("mount-controls").hidden = cameraMode !== "usb";
    setPreviewOrientation(info.preview_rotation);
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
    const exams = await request("/exams/local?limit=100");
    for (const exam of exams.items) {
      const option = document.createElement("option");
      option.value = exam.id;
      option.textContent = exam.title;
      $("auto-exam").append(option);
    }
    renderScanner(await request("/scanner/status"));
    renderPeripherals(await request("/peripherals/status"));
    await refreshSync();
    const rosterWorkspace = initRosterWorkspace({ request, action, notice });
    await rosterWorkspace.refreshAll();
    scannerEvents = new EventSource("/scanner/events");
    scannerEvents.onmessage = (event) => renderScanner(JSON.parse(event.data));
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
  if (cameraMode !== "usb") previewLoop();
}
window.addEventListener("pagehide", () => {
  live = false;
  $("preview").removeAttribute("src");
  if (scannerEvents) scannerEvents.close();
  if (objectUrl) URL.revokeObjectURL(objectUrl);
});
initialize();
