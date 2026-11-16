"""Validate export compatibility using configs only, without neural imports."""

import unittest

from cap_training.train_grader import validate_export_pooling


class PoolingTests(unittest.TestCase):
    def test_accepts_actual_mean_config_across_versions(self) -> None:
        for config in (
            {"pooling_mode": "mean"},
            {"pooling_mode": ["mean"]},
            {"pooling_mode": ("mean",)},
            {"pooling_mode_mean_tokens": True, "pooling_mode_cls_token": False},
        ):
            with self.subTest(config=config):
                validate_export_pooling(config)

    def test_rejects_other_combined_or_unknown_configurations(self) -> None:
        for config in (
            {},
            {"pooling_mode": "cls"},
            {"pooling_mode": ["mean", "max"]},
            {"pooling_mode": None},
            {"pooling_mode_mean_tokens": True, "pooling_mode_cls_token": True},
            {"pooling_mode": "lasttoken", "pooling_mode_mean_tokens": True},
        ):
            with self.subTest(config=config), self.assertRaises(RuntimeError):
                validate_export_pooling(config)


if __name__ == "__main__":
    unittest.main()
