import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

_MODULE_PATH = Path(__file__).with_name("validate_results.py")
_SPEC = importlib.util.spec_from_file_location("hicache_l2_validate_results", _MODULE_PATH)
validator = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(validator)


def complete_record():
    result = {
        "input_token_count": 12,
        "ttft_s": 2.0,
        "total_s": 3.0,
        "output_token_events": 1,
        "cached_tokens_details": {"device": 0, "host": 12, "storage": 0},
    }
    cold = {
        **result,
        "ttft_s": 1.0,
        "cached_tokens_details": {"device": 0, "host": 0, "storage": 0},
    }
    return {
        "schema_version": 1,
        "benchmark": "sglang-hicache-l2-single-gpu",
        "run_id": "20260828T000000Z",
        "status": "complete",
        "args": {
            "sglang_commit": "0123456789abcdef0123456789abcdef01234567",
            "num_trials": 1,
            "prefix_tokens": 8,
            "tail_tokens": 4,
            "max_new_tokens": 1,
            "evict_request_tokens": 6,
            "min_host_hit_ratio": 0.9,
        },
        "server": {
            "tp_size": 1,
            "dp_size": 1,
            "pp_size": 1,
            "attn_cp_size": 1,
            "speculative_algorithm": None,
            "enable_hierarchical_cache": True,
            "hicache_host_memory_mode": "cache",
            "hicache_write_policy": "write_through",
            "enable_metrics": True,
            "enable_cache_report": True,
            "hicache_storage_backend": None,
            "memory_usage": {"token_capacity": 20},
        },
        "eviction": {"num_requests": 1, "request_tokens": 6},
        "phases": {
            "W": [result],
            "E": [
                {
                    **result,
                    "input_token_count": 6,
                    "cached_tokens_details": {"device": 0, "host": 6, "storage": 0},
                }
            ],
        },
        "measurement_plan": [["R", "P"]],
        "trials": [
            {
                "trial": 0,
                "order": ["R", "P"],
                "results": {"R": result, "P": cold},
                "ttft_ratio_r_over_p": 2.0,
            }
        ],
        "metrics": {
            "counter_deltas": {
                "sglang:hicache_backup_tokens_total": 12.0,
                "sglang:evicted_tokens_total": 6.0,
                "sglang:load_back_tokens_total": 12.0,
            }
        },
        "summary": {
            "reload": {"n": 1},
            "cold_prefill": {"n": 1},
            "paired_ttft_ratio_median": 2.0,
            "scope": "single-GPU HiCache L2 microbenchmark; not an issue #31600 reproduction",
        },
    }


def l3_complete_record():
    record = complete_record()
    record["args"]["expected_storage_backend"] = "file"
    record["server"]["hicache_storage_backend"] = "file"
    record["trials"][0]["results"]["R"]["cached_tokens_details"] = {
        "device": 0,
        "host": 0,
        "storage": 12,
    }
    record["metrics"]["counters_before"] = {
        "sglang:backuped_tokens_total": 0.0,
    }
    record["metrics"]["stage_counters"] = {
        "post_write": {"sglang:backuped_tokens_total": 12.0},
        "post_evict": {"sglang:backuped_tokens_total": 18.0},
        "post_measure": {"sglang:backuped_tokens_total": 18.0},
    }
    return record


def main_metrics_complete_record():
    """main 服务生成的包：新增 storage prefetch 指标（None = 旧服务缺失形态）。"""
    record = l3_complete_record()
    record["metrics"]["counter_deltas"].update(
        {
            "sglang:storage_prefetch_hit_tokens_total": 4096.0,
            "sglang:storage_backup_failed_tokens_total": None,
            'sglang:storage_prefetch_unfulfilled_tokens_total{reason="host_capacity"}': 256.0,
            'sglang:storage_prefetch_unfulfilled_tokens_total{reason="dropped"}': 0.0,
        }
    )
    return record


def diagnostic_complete_record():
    """diagnostic 模式的 L3 包：R storage=0 带 l3_diagnostic_miss 标记，
    load_back 增量允许为 0（全冷 R 正是矩阵判定输入）。"""
    record = l3_complete_record()
    record["args"]["expect_mode"] = "diagnostic"
    record["trials"][0]["results"]["R"]["cached_tokens_details"] = {
        "device": 0,
        "host": 0,
        "storage": 0,
    }
    record["trials"][0]["results"]["R"]["l3_diagnostic_miss"] = True
    record["metrics"]["counter_deltas"]["sglang:load_back_tokens_total"] = 0.0
    return record


class ValidateResultsTest(unittest.TestCase):
    def test_complete_record(self):
        result = validator.validate_record(complete_record())
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["trials"], 1)

    def test_failed_record_is_structurally_valid(self):
        result = validator.validate_record(
            {
                "schema_version": 1,
                "benchmark": "sglang-hicache-l2-single-gpu",
                "run_id": "run",
                "status": "failed",
                "error": "service unavailable",
            }
        )
        self.assertEqual(result["status"], "failed")

    def test_rejects_cold_request_with_cache_hit(self):
        record = complete_record()
        record["trials"][0]["results"]["P"]["cached_tokens_details"]["host"] = 1
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)

    def test_rejects_host_hit_ratio_below_threshold(self):
        record = complete_record()
        record["trials"][0]["results"]["R"]["cached_tokens_details"]["host"] = 10
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)
        record["args"]["min_host_hit_ratio"] = 10 / 12
        self.assertEqual(validator.validate_record(record)["status"], "complete")

    def test_rejects_malformed_nested_summary(self):
        record = complete_record()
        record["summary"]["reload"] = None
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)

    def test_l3_complete_with_path_evidence(self):
        result = validator.validate_record(l3_complete_record())
        self.assertEqual(result["status"], "complete")

    def test_l3_complete_rejected_without_path_evidence(self):
        record = l3_complete_record()
        record["metrics"]["stage_counters"]["post_evict"] = {
            "sglang:backuped_tokens_total": 0.0
        }
        record["metrics"]["stage_counters"]["post_write"] = {
            "sglang:backuped_tokens_total": 0.0
        }
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)

    def test_l3_complete_rejected_without_stage_counters(self):
        record = l3_complete_record()
        del record["metrics"]["stage_counters"]
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)

    def test_l3_accepts_bin_growth_as_evidence(self):
        record = l3_complete_record()
        record["metrics"]["stage_counters"]["post_evict"] = {
            "sglang:backuped_tokens_total": 0.0
        }
        record["storage_snapshots"] = {
            "storage_dir": "/tmp/hicache",
            "pre_write": [],
            "post_write": [{"name": "a.bin", "size": 1024, "mtime": 1.0}],
            "post_evict": [
                {"name": "a.bin", "size": 1024, "mtime": 1.0},
                {"name": "b.bin", "size": 2048, "mtime": 2.0},
            ],
        }
        result = validator.validate_record(record)
        self.assertEqual(result["status"], "complete")

    def test_complete_accepts_main_metric_counters(self):
        result = validator.validate_record(main_metrics_complete_record())
        self.assertEqual(result["status"], "complete")

    def test_diagnostic_complete_allows_zero_storage_and_load_back(self):
        result = validator.validate_record(diagnostic_complete_record())
        self.assertEqual(result["status"], "complete")

    def test_diagnostic_zero_storage_requires_miss_flag(self):
        record = diagnostic_complete_record()
        record["trials"][0]["results"]["R"].pop("l3_diagnostic_miss")
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)

    def test_rejects_invalid_diagnostic_load_back_and_miss_markers(self):
        for base, delta, miss in (
            (diagnostic_complete_record, -1, True),
            (l3_complete_record, 0, False),
            (l3_complete_record, 12, True),
            (complete_record, 0, False),
        ):
            record = base()
            record["args"]["expect_mode"] = "diagnostic"
            record["metrics"]["counter_deltas"]["sglang:load_back_tokens_total"] = delta
            record["trials"][0]["results"]["R"]["l3_diagnostic_miss"] = miss
            with self.subTest(base=base, delta=delta), self.assertRaises(validator.ValidationError):
                validator.validate_record(record)
        record = diagnostic_complete_record()
        record["trials"][0]["results"]["R"]["cached_tokens_details"]["host"] = 1
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)

    def test_rejects_conflicting_generation_counts(self):
        for field, value in (
            ("output_token_events", True),
            ("output_token_events", 2),
            ("completion_tokens", 0),
            ("prompt_tokens", 11),
            ("cached_tokens", 1),
        ):
            record = complete_record()
            record["trials"][0]["results"]["P"][field] = value
            with (
                self.subTest(field=field, value=value),
                self.assertRaises(validator.ValidationError),
            ):
                validator.validate_record(record)
        record = complete_record()
        record["args"]["max_new_tokens"] = 8
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)

    def test_rejects_summary_inconsistent_with_raw_measurements(self):
        for field in ("ttft_median_s", "ttft_mean_s", "total_median_s"):
            record = complete_record()
            record["summary"]["reload"][field] = 99
            with self.subTest(field=field), self.assertRaises(validator.ValidationError):
                validator.validate_record(record)
        record = complete_record()
        record["summary"]["l2_slower_than_cold_in_this_run"] = False
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)

    def test_recomputes_counters_from_snapshots(self):
        record = complete_record()
        metrics = record["metrics"]
        metrics["counters_before"] = {key: None for key in metrics["counter_deltas"]}
        metrics["counters_after"] = metrics["counter_deltas"].copy()
        self.assertEqual(validator.validate_record(record)["status"], "complete")
        metrics["counters_before"]["sglang:evicted_tokens_total"] = 5
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)
        del metrics["counters_before"]
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)

    def test_validates_stage_counters_and_final_snapshot(self):
        name = "sglang:backuped_tokens_total"
        for stage in ("post_write", "post_measure", "post_drain"):
            for bad in ({}, -1, float("nan")):
                record = l3_complete_record()
                record["metrics"]["stage_counters"][stage] = {name: bad}
                with self.subTest(stage=stage, bad=bad), self.assertRaises(validator.ValidationError):
                    validator.validate_record(record)

        record = l3_complete_record()
        metrics = record["metrics"]
        deltas = metrics["counter_deltas"]
        metrics["counters_before"].update(dict.fromkeys(deltas))
        deltas[name] = 18
        metrics["counters_after"] = deltas.copy()
        metrics["stage_counters"]["post_measure"] = deltas.copy()
        self.assertEqual(validator.validate_record(record)["status"], "complete")
        deltas[name] = 777
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)
        deltas[name] = 18
        metrics["stage_counters"]["post_measure"][name] = 1
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)

    def test_recomputes_eviction_plan(self):
        record = complete_record()
        record["args"].update(evict_total_tokens=5, evict_factor=1.1)
        record["eviction"].update(device_token_capacity=20, target_total_tokens=5)
        self.assertEqual(validator.validate_record(record)["status"], "complete")
        record["eviction"]["device_token_capacity"] = 999
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)
        record["eviction"]["device_token_capacity"] = 20
        record["args"]["evict_total_tokens"] = 1200
        record["eviction"]["target_total_tokens"] = 1200
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)
        record["args"]["evict_total_tokens"] = None
        record["eviction"]["target_total_tokens"] = 5
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)
        record["eviction"].update(target_total_tokens=22, num_requests=4)
        record["phases"]["E"] *= 4
        self.assertEqual(validator.validate_record(record)["status"], "complete")

    def test_rejects_reordered_pairs_and_inconsistent_trial_ids(self):
        record = complete_record()
        record["trials"][0]["trial"] = 2
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)
        record = complete_record()
        record["args"]["seed"] = 31600
        record["measurement_plan"][0] = ["P", "R"]
        record["trials"][0]["order"] = ["P", "R"]
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)

    def test_rejects_invalid_l3_path_evidence(self):
        record = l3_complete_record()
        del record["metrics"]["stage_counters"]["post_measure"]
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)
        for value in (-1, "12", True, None):
            record = l3_complete_record()
            record["metrics"]["stage_counters"]["post_evict"]["sglang:backuped_tokens_total"] = 0
            record["storage_snapshots"] = {
                "pre_write": [],
                "post_evict": [{"name": "page.bin", "size": value}],
            }
            with self.subTest(value=value), self.assertRaises(validator.ValidationError):
                validator.validate_record(record)

    def test_strict_mode_still_rejects_zero_storage(self):
        # 同形状包不带 expect_mode（旧 strict 语义）必须继续报错
        record = diagnostic_complete_record()
        record["args"].pop("expect_mode")
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)

    def test_complete_accepts_absent_main_metric_counters(self):
        # 6afee75f 生成的包完全不含新指标键，旧判据原样通过
        result = validator.validate_record(l3_complete_record())
        self.assertEqual(result["status"], "complete")

    def test_complete_rejects_non_numeric_main_counter(self):
        record = main_metrics_complete_record()
        record["metrics"]["counter_deltas"]["sglang:storage_prefetch_hit_tokens_total"] = (
            "4096"
        )
        with self.assertRaises(validator.ValidationError):
            validator.validate_record(record)

    def test_failed_with_classification_is_valid(self):
        result = validator.validate_record(
            {
                "schema_version": 1,
                "benchmark": "sglang-hicache-l2-single-gpu",
                "run_id": "run",
                "status": "failed",
                "error": "R 未形成足够的分层命中",
                "failure_classification": "index_evicted",
            }
        )
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure_classification"], "index_evicted")

    def test_failed_rejects_unknown_classification(self):
        record = {
            "schema_version": 1,
            "benchmark": "sglang-hicache-l2-single-gpu",
            "run_id": "run",
            "status": "failed",
            "error": "x",
        }
        for invalid in ("made_up_reason", []):
            with self.subTest(invalid=invalid), self.assertRaises(validator.ValidationError):
                validator.validate_record({**record, "failure_classification": invalid})

    def test_cli_reads_json_result(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "result.json"
            path.write_text(json.dumps(complete_record()), encoding="utf-8")
            self.assertEqual(validator.main([str(path)]), 0)


if __name__ == "__main__":
    unittest.main()
