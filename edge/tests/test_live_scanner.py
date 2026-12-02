"""Persistent-camera recovery, idle gates, durable queues and actual OMR handoff."""

import http.client
import json
import socket
import struct
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

import cv2
import numpy as np
import uvicorn
from fastapi.testclient import TestClient

from edge_node.api import create_app
from edge_node.camera import CameraError, CapturedImage, UsbCamera
from edge_node.capture_queue import CaptureQueue, QueueFull
from edge_node.config import EDGE_ROOT, Settings
from edge_node.grading import jpeg
from edge_node.layout import Template
from edge_node.live_camera import PacketReader, UsbStream
from edge_node.paper_gate import PaperGate
from edge_node.paper_render import render_paper
from edge_node.sheets import usb_camera_frame
from edge_node.usb_stream_worker import native_jpeg


def wait_for(predicate, timeout=4):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("Condition did not become true before deadline")


class StreamTests(unittest.TestCase):
    def test_native_uvc_padding_is_removed_without_reencoding_pixels(self):
        original = (EDGE_ROOT / "demo_images/demo-perfect.jpg").read_bytes()
        self.assertEqual(native_jpeg(original + b"\0" * 511), original)
        self.assertEqual(native_jpeg(original), original)
        with self.assertRaisesRegex(RuntimeError, "incomplete MJPEG"):
            native_jpeg(b"\xff\xd8broken")

    def settings(self, **changes):
        return Settings(_env_file=None, **changes)

    def test_framing_handles_partial_reads_and_rejects_unbounded_allocations(self):
        parser = PacketReader()
        packet = struct.pack("!I", 4) + b"Fabc"
        self.assertEqual(parser.feed(packet[:3]), [])
        self.assertEqual(
            parser.feed(packet[3:] + packet), [(b"F", b"abc"), (b"F", b"abc")]
        )
        for length in (0, 10**8):
            with self.assertRaises(CameraError):
                PacketReader().feed(struct.pack("!I", length))

    def engine(self, *, stall=False):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data = (EDGE_ROOT / "demo_images/demo-perfect.jpg").read_bytes()
        (root / "frame.jpg").write_bytes(data)
        code = (
            "import sys,time,struct,json\nfrom pathlib import Path\n"
            f"data=Path({str(root / 'frame.jpg')!r}).read_bytes()\n"
            "def send(kind,data):\n"
            " sys.stdout.buffer.write(struct.pack('!I',len(data)+1)+kind+data)\n"
            " sys.stdout.buffer.flush()\n"
            "send(b'I',b'{\"exposure_lock_supported\":false}')\n"
            "send(b'F',data)\n"
            + (
                "time.sleep(30)\n"
                if stall
                else "while True:\n time.sleep(.04);send(b'F',data)\n"
            )
        )
        stream = UsbStream(self.settings(camera_timeout_s=0.4 if stall else 2))
        stream._command = lambda: [sys.executable, "-u", "-c", code]
        self.addCleanup(stream.close)
        return stream

    def test_viewers_share_camera_and_slow_viewer_drops_backlog(self):
        stream = self.engine()
        first, second = stream.frames(), stream.frames()
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = pool.submit(next, first), pool.submit(next, second)
            self.assertIn(b"Content-Type: image/jpeg", a.result(timeout=3))
            self.assertIn(b"Content-Type: image/jpeg", b.result(timeout=3))
        starts = stream.starts
        seq = stream.sequence
        time.sleep(0.2)
        part = next(first)
        new_seq = int(part.split(b"X-Frame-Sequence: ")[1].split(b"\r\n")[0])
        self.assertGreater(new_seq, seq + 1)
        self.assertEqual(stream.starts, starts)
        self.assertEqual(stream.viewers, 2)
        self.assertFalse(stream.status()["exposure_lock_supported"])
        first.close()
        second.close()
        self.assertEqual(stream.viewers, 0)

    def test_stalled_worker_is_killed_and_restarts_without_camera_fallback(self):
        stream = self.engine(stall=True)
        stream.latest()
        initial = stream.process
        wait_for(lambda: stream.starts >= 2, timeout=4)
        self.assertIsNotNone(initial.poll())
        self.assertNotEqual(stream.process.pid, initial.pid)
        stream.latest(timeout=1)
        stream.close()
        self.assertFalse(stream.thread.is_alive())

    def test_http_disconnect_releases_preview_subscription(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        settings = self.settings(local_db_path=root / "store.db", local_min_free_mb=0)
        camera = UsbCamera(settings)
        camera._live = self.engine()
        with patch("edge_node.api.create_camera", return_value=camera):
            app = create_app(settings)
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=2)
        )
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            wait_for(lambda: server.started)
            connection = http.client.HTTPConnection(
                "127.0.0.1", listener.getsockname()[1], timeout=3
            )
            connection.request("GET", "/preview/stream")
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertIn(b"--frame", response.readline())
            self.assertEqual(camera.live.viewers, 1)
            response.close()
            connection.close()
            wait_for(lambda: camera.live.viewers == 0, timeout=3)
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            listener.close()
        self.assertFalse(thread.is_alive())


class PaperGateTests(unittest.TestCase):
    def setUp(self):
        self.empty = np.full((135, 240), 25, np.uint8)
        self.paper = self.empty.copy()
        self.paper[12:123, 80:160] = 240

    def test_empty_static_scene_limits_marker_probes(self):
        gate = PaperGate(0.4)
        for i in range(100):
            self.assertEqual(
                gate.update(self.empty, i * 0.25).phase, "waiting_for_paper"
            )
        self.assertEqual(gate.outline_checks, 1)
        self.assertEqual(gate.marker_checks, 13)

    def test_stability_latch_and_removal_prevent_duplicate_capture(self):
        gate = PaperGate(0.4)
        gate.update(self.empty, 0)
        self.assertEqual(gate.update(self.paper, 1).phase, "moving")
        self.assertEqual(gate.update(self.paper, 1.25).phase, "hold_still")
        self.assertTrue(gate.update(self.paper, 1.75).confirm_markers)
        gate.latch()
        for i in range(20):
            now = 2 + i * 0.25
            decision = gate.update(self.paper, now)
            self.assertEqual(decision.phase, "remove_paper")
            if decision.confirm_markers:
                gate.observe_removal(True, now)
        self.assertEqual(gate.update(self.empty, 8).phase, "moving")
        for now, visible in (
            (8.25, False),
            (8.75, True),
            (9.25, False),
            (10.25, False),
        ):
            self.assertTrue(gate.update(self.empty, now).confirm_markers)
            gate.observe_removal(visible, now)
            self.assertEqual(gate.latched, now < 10.25)
        self.assertEqual(gate.update(self.empty, 10.5).phase, "waiting_for_paper")
        self.assertFalse(gate.latched)

    def test_missing_markers_can_retry_without_movement_at_a_bounded_rate(self):
        gate = PaperGate(0.4)
        gate.update(self.paper, 0)
        self.assertTrue(gate.update(self.paper, 0.5).confirm_markers)
        gate.missing_markers()
        checks = gate.marker_checks
        for i in range(20):
            self.assertEqual(
                gate.update(self.paper, 1 + i * 0.25).phase, "markers_missing"
            )
        self.assertEqual(gate.marker_checks, checks + 2)
        gate.update(self.empty, 8)
        self.assertEqual(gate.update(self.empty, 8.5).phase, "waiting_for_paper")

    def test_small_corner_adjustment_can_retry_marker_confirmation(self):
        gate = PaperGate(0.4)
        obstructed = self.paper.copy()
        obstructed[15:23, 85:93] = 30
        gate.update(obstructed, 0)
        self.assertTrue(gate.update(obstructed, 0.5).confirm_markers)
        gate.missing_markers()
        self.assertEqual(gate.update(self.paper, 1).phase, "hold_still")
        self.assertTrue(gate.update(self.paper, 1.5).confirm_markers)

    def test_paper_outline_is_detected_on_a_light_backing(self):
        frame = np.full((135, 240), 220, np.uint8)
        frame[12:123, 80:160] = 252
        gate = PaperGate(0.4)
        self.assertEqual(gate.update(frame, 0).phase, "hold_still")
        self.assertTrue(gate.update(frame, 0.5).confirm_markers)

    def test_contour_vertex_order_changes_do_not_restart_stability_timer(self):
        gate = PaperGate(0.4)
        quad = np.array([[80, 12], [160, 12], [160, 123], [80, 123]], np.float32)
        with patch.object(
            gate, "outline", side_effect=[quad, np.roll(quad, 2, axis=0)]
        ):
            gate.update(self.paper, 0)
            self.assertTrue(gate.update(self.paper, 0.5).confirm_markers)


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data = (EDGE_ROOT / "demo_images/demo-perfect.jpg").read_bytes()
        self.image = CapturedImage(data, 2592, 1944, 0, False, "usb")

    def test_queue_bounds_restart_recovery_and_original_bytes(self):
        queue = CaptureQueue(self.root, 1, 0)
        job = queue.enqueue(self.image, {"exam_id": None})
        with self.assertRaises(QueueFull):
            queue.enqueue(self.image, {})
        self.assertEqual(queue.next()["id"], job["id"])
        reopened = CaptureQueue(self.root, 1, 0)
        reopened.recover()
        resumed = reopened.next()
        self.assertEqual(resumed["id"], job["id"])
        self.assertEqual(reopened.image(resumed).jpeg, self.image.jpeg)
        reopened.finish(job["id"], "analyzed", {"quality": {"accepted": True}})
        self.assertEqual(reopened.get(job["id"])["state"], "analyzed")
        self.assertTrue(reopened.get_setting("paper_latched"))

    def test_corruption_fails_without_deleting_evidence(self):
        queue = CaptureQueue(self.root, 2, 0)
        job = queue.enqueue(self.image, {})
        path = self.root / f"{job['id']}.jpg"
        path.write_bytes(b"corrupt")
        with self.assertRaisesRegex(Exception, "checksum"):
            queue.image(job)
        self.assertTrue(path.exists())

    def settings(self):
        return Settings(
            _env_file=None,
            mock_camera=True,
            local_db_path=self.root / "students.db",
            local_min_free_mb=0,
        )

    def test_background_quality_and_grading_preserve_identity_and_are_idempotent(self):
        app = create_app(self.settings())
        with TestClient(app) as client:
            template = next(
                t
                for t in client.get("/templates").json()["templates"]
                if t["id"] == "demo-v1"
            )
            key = {q["id"]: q["options"][0]["label"] for q in template["questions"]}
            exam_response = client.post(
                "/exams/local",
                json={
                    "title": "Queue test",
                    "template_id": "demo-v1",
                    "answer_key": key,
                },
            )
            self.assertEqual(exam_response.status_code, 201, exam_response.text)
            exam_id = exam_response.json()["id"]
            queue = app.state.scanner.queue
            first = queue.enqueue(self.image, {"exam_id": None})
            second = queue.enqueue(self.image, {"exam_id": exam_id})
            app.state.scanner.wake.set()
            wait_for(lambda: queue.get(second["id"])["state"] == "graded", timeout=5)
            self.assertEqual(queue.get(first["id"])["state"], "analyzed")
            self.assertEqual(
                client.get(f"/scanner/jobs/{first['id']}/raw.jpg").content,
                self.image.jpeg,
            )
            self.assertEqual(client.get("/health").json()["storage"]["submissions"], 1)
            # Simulate a crash after durable grading but before acknowledging the job.
            queue.finish(second["id"], "pending", None)
            app.state.scanner.wake.set()
            wait_for(lambda: queue.get(second["id"])["state"] == "graded", timeout=5)
            self.assertEqual(client.get("/health").json()["storage"]["submissions"], 1)
            self.assertIsNone(queue.get(second["id"])["result"].get("student_ref"))
            self.assertEqual(
                client.post("/scanner/config", json={"enabled": True}).status_code, 422
            )
            self.assertEqual(client.get("/preview/stream").status_code, 409)

    def test_autocapture_requires_markers_and_queues_once_until_removal(self):
        good = self.image.jpeg
        missing = (EDGE_ROOT / "demo_images/demo-missing-marker.jpg").read_bytes()
        ok, encoded = cv2.imencode(".jpg", np.full((1944, 2592), 34, np.uint8))
        self.assertTrue(ok)
        empty = encoded.tobytes()

        class Source:
            data = empty
            sequence = 0

            def latest(self, **kwargs):
                self.sequence += 1
                return self.sequence, self.data

            def status(self):
                return {"fps": 8, "viewers": 0, "available": True}

            def close(self):
                pass

        settings = self.settings().model_copy(
            update={
                "mock_camera": False,
                "auto_capture_enabled": True,
                "paper_stable_s": 0.3,
                "paper_detection_hz": 8,
            }
        )
        camera = UsbCamera(settings)
        source = Source()
        camera._live = source
        with patch("edge_node.api.create_camera", return_value=camera):
            app = create_app(settings)
        with TestClient(app) as client:
            scanner = app.state.scanner
            wait_for(lambda: scanner.phase == "waiting_for_paper")
            self.assertEqual(scanner.gate.marker_checks, 0)
            self.assertEqual(scanner.queue.summary()["jobs"], [])
            source.data = missing
            wait_for(lambda: scanner.phase == "markers_missing")
            self.assertEqual(scanner.queue.summary()["jobs"], [])
            source.data = empty
            wait_for(lambda: scanner.phase == "waiting_for_paper")
            source.data = good
            wait_for(lambda: len(scanner.queue.summary()["jobs"]) == 1)
            job = scanner.queue.summary()["jobs"][0]
            wait_for(lambda: scanner.queue.get(job["id"])["state"] == "analyzed")
            self.assertEqual(scanner.queue.image(job).jpeg, good)
            time.sleep(0.5)
            self.assertEqual(len(scanner.queue.summary()["jobs"]), 1)
            source.data = empty
            wait_for(lambda: not scanner.gate.latched)
            definition = json.loads(
                (EDGE_ROOT.parent / "templates/exams/virtual-science.json").read_text()
            )
            exam = client.post("/papers/local", json=definition).json()
            student = client.post(
                "/students/local", json={"student_code": "AUTO-1", "name": "Auto Test"}
            ).json()
            configured = client.post(
                "/scanner/config", json={"enabled": True, "exam_id": exam["id"]}
            )
            self.assertEqual(configured.status_code, 200, configured.text)
            attempt = uuid4().hex
            template = Template.model_validate(exam["template"])
            self.assertEqual(template.page_count, 2)
            marks = {q: [answer] for q, answer in exam["answer_key"].items()}
            for page in (2, 1):
                pixels = render_paper(
                    template, exam["id"], student, attempt, page, marks
                )
                frame = usb_camera_frame(pixels, skewed=True, background=255)
                source.data = jpeg(frame)
                thumbnail = cv2.imdecode(
                    np.frombuffer(source.data, np.uint8), cv2.IMREAD_REDUCED_GRAYSCALE_8
                )
                self.assertIsNone(PaperGate.outline(thumbnail))
                expected_pages = [2] if page == 2 else [1, 2]
                wait_for(
                    lambda expected_pages=expected_pages: any(
                        item["id"] == attempt
                        and item["received_pages"] == expected_pages
                        for item in app.state.store.paper_attempts(exam["id"])
                    ),
                    timeout=8,
                )
                markers = client.get("/scanner/status").json()["markers"]
                self.assertEqual({marker["id"] for marker in markers}, {0, 1, 2, 3})
                self.assertTrue(all(len(marker["points"]) == 4 for marker in markers))
                if page == 2:
                    self.assertIsNone(app.state.store.get_submission(attempt))
                    self.assertTrue(scanner.gate.latched)
                    self.assertEqual(
                        scanner.queue.get_setting("latched_paper"),
                        [exam["id"], attempt, 2],
                    )
            self.assertEqual(len(scanner.queue.summary()["jobs"]), 3)
            saved = client.get(
                "/submissions/local", params={"exam_id": exam["id"]}
            ).json()["items"][0]
            self.assertEqual(saved["student_name"], student["name"])
            self.assertEqual(saved["grading_status"], "final")
            self.assertEqual(saved["objective_score"], 8)
            self.assertEqual(saved["objective_max_score"], 8)
            self.assertEqual(saved["sync_status"], "pending")
            report = app.state.store.get_submission(attempt)
            self.assertEqual(len(report["grading"]["answers"]), 6)
            self.assertEqual(report["paper_status"]["received_pages"], [1, 2])
            grading_by_page = {
                page["paper"]["page"]: page["grading_ms"]
                for page in report["grading"]["page_reports"]
            }
            self.assertEqual(
                saved["grading_ms"], round(sum(grading_by_page.values()), 2)
            )
            wait_for(
                lambda: all(
                    job["state"] == "graded"
                    for job in scanner.status()["queue"]["jobs"]
                    if job["exam_id"] == exam["id"]
                )
            )
            jobs = client.get("/scanner/status").json()["queue"]["jobs"]
            exam_jobs = [job for job in jobs if job["exam_id"] == exam["id"]]
            self.assertEqual(
                [job["grading_ms"] for job in exam_jobs],
                [grading_by_page[1], grading_by_page[2]],
            )
            time.sleep(1.3)
            self.assertEqual(len(scanner.queue.summary()["jobs"]), 3)
