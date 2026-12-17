import unittest
from unittest.mock import Mock, patch

import httpx
from fastapi import HTTPException

from edge_node.config import Settings
from edge_node.grading_timing import ai_timing
from edge_node.heavy import WrittenReference, score_written


class WrittenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Mock()
        self.store.get_submission.return_value = {
            "student_id": "private",
            "grading": {
                "crops": [
                    {"id": "q1", "kind": "essay", "points": 4},
                    {"id": "id", "kind": "student_id"},
                ]
            },
        }
        self.store.image.return_value = b"jpeg"
        self.cfg = Settings(_env_file=None, heavy_api_key="test-key")

    def score(self, qid: str = "q1") -> dict:
        return score_written(
            self.store, self.cfg, "private", qid, WrittenReference(model_answer="ATP")
        )

    @patch("edge_node.heavy.httpx.post")
    def test_only_crop_sent(self, post: Mock) -> None:
        post.return_value.json.return_value = {
            "questions": [{"question_id": "q1", "ocr_text": "ATP"}],
            "persisted": False,
            "grading_status": "needs_review",
        }
        result = self.score()
        self.assertFalse(result["persisted"])
        self.assertGreaterEqual(ai_timing(result["questions"])["ai_ms"], 0)
        payload = post.call_args.kwargs["json"]
        self.assertNotIn("private", str(payload))
        self.assertFalse(payload["finalize"])
        self.assertEqual(payload["rubrics"][0]["max_points"], 4)

    def test_batch_elapsed_counts_parallel_requests_once(self) -> None:
        batch = dict(ocr_text="Answer", ai_batch_id="a", ai_batch_ms=1210)
        other = dict(batch, ai_batch_id="b", ai_batch_ms=500)
        self.assertEqual(ai_timing([batch, batch, other]), {"ai_ms": 1710})
        self.assertEqual(
            ai_timing([dict(batch, first_ai_ms=720)]),
            {"ai_ms": 720, "refinement_ms": 1210},
        )
        self.assertEqual(
            ai_timing([dict(ocr_text="Older", ocr_ms=120, grading_ms=45)]),
            {"ai_inference_ms": 165},
        )
        ref = WrittenReference(
            model_answer="Example", semantic_weight=0.3, keyword_weight=0.7
        )
        self.assertEqual((ref.semantic_weight, ref.keyword_weight), (1, 0))

    @patch("edge_node.heavy.httpx.post")
    def test_excludes_identity_and_handles_offline(self, post: Mock) -> None:
        with self.assertRaises(HTTPException) as error:
            self.score("id")
        self.assertEqual(error.exception.status_code, 422)
        post.assert_not_called()
        post.side_effect = httpx.ConnectError("offline")
        with self.assertRaises(HTTPException) as error:
            self.score()
        self.assertEqual(error.exception.status_code, 503)
        self.store.save.assert_not_called()
