import argparse
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

_MODULE_PATH = Path(__file__).with_name("workload.py")
_SPEC = importlib.util.spec_from_file_location("hicache_l2_workload", _MODULE_PATH)
workload = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(workload)

# main 的 storage prefetch 指标族样例（含带时间戳样本与 collector 预建的
# 0 值序列）
_MAIN_METRICS_TEXT = (
    'sglang:storage_prefetch_unfulfilled_tokens_total{reason="host_capacity"} 256\n'
    'sglang:storage_prefetch_unfulfilled_tokens_total{reason="dropped"} 128 1234567890\n'
    'sglang:storage_prefetch_unfulfilled_tokens_total{reason="below_threshold"} 64\n'
    'sglang:storage_prefetch_unfulfilled_tokens_total{reason="anchor_lost"} 0\n'
    "sglang:storage_prefetch_hit_tokens_total 4096\n"
    "sglang:storage_backup_failed_tokens_total 32\n"
)


class FakeResponse:
    def __init__(self, lines):
        self.lines = lines

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def raise_for_status(self):
        return None

    def iter_lines(self, decode_unicode=False):
        return iter(self.lines)


class FakeSession:
    def __init__(self, response):
        self.response = response

    def post(self, *args, **kwargs):
        return self.response


class WorkloadTest(unittest.TestCase):
    def _args(self, *options):
        with patch("sys.argv", ["workload.py", *options]):
            return workload.parse_args()

    def test_formal_run_requires_a_commit_sha(self):
        with self.assertRaises(ValueError):
            workload.validate_args(self._args())

    def test_formal_run_accepts_a_valid_commit_sha(self):
        workload.validate_args(self._args("--sglang-commit", "a" * 40))

    def test_rejects_invalid_timing_and_pressure_before_contacting_server(self):
        for option, value in (
            ("--timeout", "0"),
            ("--timeout", "inf"),
            ("--backup-wait", "nan"),
            ("--evict-factor", "inf"),
            ("--post-evict-wait", "-1"),
            ("--post-evict-wait", "inf"),
            ("--salt-mode", "none"),
        ):
            args = self._args("--dry-run", option, value)
            with self.subTest(option=option, value=value), self.assertRaises(ValueError):
                workload.validate_args(args)
        workload.validate_args(
            self._args("--dry-run", "--salt-mode", "none", "--evict-content-mode", "per-request")
        )

    def test_exact_token_ids(self):
        self.assertEqual(
            workload.build_exact_token_ids([1, 2, 3], 8),
            [1, 2, 3, 1, 2, 3, 1, 2],
        )

    def test_measurement_plan_is_reproducible_and_balanced(self):
        first = workload.build_measurement_plan(8, 31600)
        second = workload.build_measurement_plan(8, 31600)
        self.assertEqual(first, second)
        self.assertEqual(first.count(["R", "P"]), 4)
        self.assertEqual(first.count(["P", "R"]), 4)

    def test_metric_total_aggregates_labels_and_timestamp(self):
        metrics = (
            'sglang:load_back_tokens_total{pool="kv"} 12\n'
            'sglang:load_back_tokens_total{pool="draft"} 3 123456\n'
        )
        self.assertEqual(
            workload.metric_total(metrics, "sglang:load_back_tokens_total"), 15
        )

    def test_metric_labels_can_contain_whitespace(self):
        name = "sglang:storage_prefetch_unfulfilled_tokens_total"
        metrics = name + '{model_name="model A",reason="dropped"} 42\n'
        self.assertEqual(workload.metric_total(metrics, name), 42)
        self.assertEqual(workload.metric_reason_totals(metrics, name), {"dropped": 42})

    def test_cache_validation_distinguishes_host_and_cold(self):
        reload = {
            "rid": "R",
            "input_token_count": 100,
            "cached_tokens_details": {"device": 0, "host": 95, "storage": 0},
        }
        cold = {
            "rid": "P",
            "input_token_count": 100,
            "cached_tokens_details": {"device": 0, "host": 0, "storage": 0},
        }
        workload.validate_cache_result("R", reload, 0.9)
        workload.validate_cache_result("P", cold, 0.9)
        with self.assertRaises(RuntimeError):
            workload.validate_cache_result("P", reload, 0.9)

    def test_host_hit_ratio_is_not_rounded_down(self):
        reload = {
            "rid": "R",
            "input_token_count": 12,
            "cached_tokens_details": {"device": 0, "host": 10, "storage": 0},
        }
        workload.validate_cache_result("R", reload, 10 / 12)
        with self.assertRaises(RuntimeError):
            workload.validate_cache_result("R", reload, 0.9)
        reload["cached_tokens_details"]["host"] = 0
        with self.assertRaises(RuntimeError):
            workload.validate_cache_result("R", reload, 0.01)

    def test_diagnostic_mode_records_l3_miss_instead_of_raising(self):
        miss = {
            "rid": "R-x",
            "input_token_count": 100,
            "cached_tokens_details": {"device": 0, "host": 0, "storage": 0},
        }
        # strict（默认）仍抛错——旧行为不受影响
        with self.assertRaises(RuntimeError):
            workload.validate_cache_result("R", miss, 0.9, storage_mode=True)
        workload.validate_cache_result(
            "R", miss, 0.9, storage_mode=True, expect_mode="diagnostic"
        )
        self.assertIs(miss.get("l3_diagnostic_miss"), True)
        # 命中路径不写标记
        hit = {
            "rid": "R-y",
            "input_token_count": 100,
            "cached_tokens_details": {"device": 0, "host": 0, "storage": 999},
        }
        workload.validate_cache_result(
            "R", hit, 0.9, storage_mode=True, expect_mode="diagnostic"
        )
        self.assertNotIn("l3_diagnostic_miss", hit)

    def test_counter_delta_treats_unmaterialized_before_as_zero(self):
        before = {name: None for name in workload._COUNTER_NAMES}
        after = {name: 5.0 for name in workload._COUNTER_NAMES}
        self.assertEqual(
            workload.counter_deltas(before, after),
            {name: 5.0 for name in workload._COUNTER_NAMES},
        )

    def test_metric_reason_totals_aggregates_each_label(self):
        totals = workload.metric_reason_totals(
            _MAIN_METRICS_TEXT,
            "sglang:storage_prefetch_unfulfilled_tokens_total",
        )
        self.assertEqual(
            totals,
            {
                "host_capacity": 256.0,
                "dropped": 128.0,
                "below_threshold": 64.0,
                "anchor_lost": 0.0,
            },
        )

    def test_metric_reason_totals_sums_duplicate_reason_series(self):
        metrics = (
            'sglang:storage_prefetch_unfulfilled_tokens_total{reason="dropped"} 1\n'
            'sglang:storage_prefetch_unfulfilled_tokens_total{reason="dropped"} 2\n'
        )
        self.assertEqual(
            workload.metric_reason_totals(
                metrics, "sglang:storage_prefetch_unfulfilled_tokens_total"
            ),
            {"dropped": 3.0},
        )

    def test_metric_reason_totals_absent_family_yields_empty_dict(self):
        self.assertEqual(
            workload.metric_reason_totals(
                'sglang:load_back_tokens_total{pool="kv"} 12\n',
                "sglang:storage_prefetch_unfulfilled_tokens_total",
            ),
            {},
        )

    def test_counter_snapshot_records_main_counters_and_reasons(self):
        snapshot = workload.counter_snapshot(_MAIN_METRICS_TEXT)
        self.assertEqual(snapshot["sglang:storage_prefetch_hit_tokens_total"], 4096.0)
        self.assertEqual(
            snapshot["sglang:storage_backup_failed_tokens_total"], 32.0
        )
        self.assertEqual(
            snapshot[
                'sglang:storage_prefetch_unfulfilled_tokens_total{reason="host_capacity"}'
            ],
            256.0,
        )
        self.assertEqual(
            snapshot[
                'sglang:storage_prefetch_unfulfilled_tokens_total{reason="below_threshold"}'
            ],
            64.0,
        )

    def test_counter_snapshot_without_main_metrics_keeps_legacy_shape(self):
        snapshot = workload.counter_snapshot("sglang:backuped_tokens_total 8\n")
        self.assertEqual(snapshot["sglang:backuped_tokens_total"], 8.0)
        self.assertIsNone(snapshot["sglang:storage_prefetch_hit_tokens_total"])
        self.assertIsNone(snapshot["sglang:storage_backup_failed_tokens_total"])
        self.assertEqual(
            [
                key
                for key in snapshot
                if key.startswith("sglang:storage_prefetch_unfulfilled")
            ],
            [],
        )

    def test_counter_deltas_cover_reason_labels(self):
        before = workload.counter_snapshot(_MAIN_METRICS_TEXT)
        grown = _MAIN_METRICS_TEXT.replace(
            '{reason="host_capacity"} 256', '{reason="host_capacity"} 512'
        )
        deltas = workload.counter_deltas(before, workload.counter_snapshot(grown))
        self.assertEqual(
            deltas[
                'sglang:storage_prefetch_unfulfilled_tokens_total{reason="host_capacity"}'
            ],
            256.0,
        )
        self.assertEqual(
            deltas[
                'sglang:storage_prefetch_unfulfilled_tokens_total{reason="dropped"}'
            ],
            0.0,
        )

    def test_counter_deltas_stay_none_for_absent_main_counters(self):
        empty = workload.counter_snapshot("")
        deltas = workload.counter_deltas(empty, workload.counter_snapshot(""))
        self.assertIsNone(deltas["sglang:storage_prefetch_hit_tokens_total"])
        self.assertIsNone(deltas["sglang:storage_backup_failed_tokens_total"])
        self.assertNotIn(
            'sglang:storage_prefetch_unfulfilled_tokens_total{reason="dropped"}',
            deltas,
        )

    def test_filter_metrics_captures_main_metric_lines(self):
        filtered = workload.filter_metrics(_MAIN_METRICS_TEXT)
        self.assertIn('reason="below_threshold"', filtered)
        self.assertIn("sglang:storage_prefetch_hit_tokens_total 4096", filtered)
        # 旧服务（6afee75f）的 /metrics 不含新指标族，过滤结果不受增补影响
        legacy = workload.filter_metrics("sglang:backuped_tokens_total 8\n")
        self.assertEqual(legacy, "sglang:backuped_tokens_total 8\n")

    def test_generate_parses_token_event_and_cache_details(self):
        event = (
            b'data: {"text":"x","meta_info":{"completion_tokens":1,'
            b'"prompt_tokens":8,"cached_tokens":7,'
            b'"cached_tokens_details":{"device":0,"host":7}}}'
        )
        client = workload.SGLangClient("http://unused", 1)
        client.session = FakeSession(FakeResponse([event, b"data: [DONE]"]))
        result = client.generate([1] * 8, "salt", "rid", 1)
        self.assertEqual(result["output_token_events"], 1)
        self.assertEqual(
            result["cached_tokens_details"],
            {"device": 0, "host": 7, "storage": 0},
        )

    def test_generate_rejects_malformed_sse_json(self):
        client = workload.SGLangClient("http://unused", 1)
        client.session = FakeSession(
            FakeResponse([b"data: {bad-json}", b"data: [DONE]"])
        )
        with self.assertRaises(RuntimeError):
            client.generate([1], "salt", "rid", 1)

    def _generate(self, events, target=2):
        lines = [b"data: " + json.dumps(event).encode() for event in events]
        client = workload.SGLangClient("http://unused", 1)
        client.session = FakeSession(FakeResponse([*lines, b"data: [DONE]"]))
        return client.generate([1] * 8, "salt", "rid", target)

    def test_rejects_incomplete_or_failed_generation_even_with_done(self):
        for counts in ([1], [3], [2, 1, 2], [True, 2], [-1, 2]):
            with self.subTest(counts=counts), self.assertRaises(RuntimeError):
                self._generate([{"meta_info": {"completion_tokens": n}} for n in counts])
        for meta in (
            {"finish_reason": {"type": "abort"}},
            {"finish_reason": {"type": "error"}},
            {"prompt_tokens": 7},
            {"cached_tokens": 1, "cached_tokens_details": {}},
            {"cached_tokens_details": {"host": -1}},
            {"cached_tokens_details": []},
        ):
            with self.subTest(meta=meta), self.assertRaises(RuntimeError):
                self._generate([{"meta_info": {"completion_tokens": 2, **meta}}])
        for event in ([], {"meta_info": ["invalid"]}):
            with self.subTest(event=event), self.assertRaises(RuntimeError):
                self._generate([event])

    def test_stream_preserves_counts_and_cache_across_metadata_only_events(self):
        result = self._generate(
            [
                {
                    "meta_info": {
                        "completion_tokens": 1,
                        "cached_tokens": 0,
                        "cached_tokens_details": {"storage": 6},
                    }
                },
                {"meta_info": {"completion_tokens": 1}},
                {"meta_info": {"completion_tokens": 3}},
                {"meta_info": {"finish_reason": {"type": "length"}}},
            ],
            target=3,
        )
        self.assertEqual(result["completion_tokens"], 3)
        self.assertEqual(result["output_token_events"], 3)
        self.assertEqual(result["cached_tokens_details"]["storage"], 6)

    def test_diagnostic_cli_accepts_cold_reload_only_with_path_evidence(self):
        server = {
            "tp_size": 1,
            "dp_size": 1,
            "pp_size": 1,
            "attn_cp_size": 1,
            "enable_hierarchical_cache": True,
            "enable_metrics": True,
            "enable_cache_report": True,
            "hicache_host_memory_mode": "cache",
            "hicache_storage_backend": "file",
            "hicache_write_policy": "write_through",
            "internal_states": [{"memory_usage": {"token_capacity": 10}}],
        }
        generation = {
            "input_token_count": 12,
            "output_token_events": 1,
            "ttft_s": 1.0,
            "total_s": 2.0,
            "cached_tokens_details": {"device": 0, "host": 0, "storage": 0},
        }
        for backup, expected in ((12, "complete"), (0, "failed")):
            with self.subTest(backup=backup), tempfile.TemporaryDirectory() as directory:
                argv = [
                    "workload.py",
                    "--sglang-commit",
                    "a" * 40,
                    "--output-dir",
                    directory,
                    "--num-trials",
                    "1",
                    "--prefix-tokens",
                    "8",
                    "--tail-tokens",
                    "4",
                    "--evict-request-tokens",
                    "12",
                    "--backup-wait",
                    "0",
                    "--expected-storage-backend",
                    "file",
                    "--expect-mode",
                    "diagnostic",
                ]
                after = (
                    "sglang:hicache_backup_tokens_total 12\n"
                    "sglang:evicted_tokens_total 12\n"
                    "sglang:load_back_tokens_total 0\n"
                    f"sglang:backuped_tokens_total {backup}\n"
                )
                with (
                    patch("sys.argv", argv),
                    patch.object(workload, "local_gpu_inventory", return_value=None),
                    patch.object(workload, "SGLangClient") as client_class,
                ):
                    client = client_class.return_value
                    client.get_json.side_effect = [server, {}]
                    client.tokenize.return_value = ([1], 128)
                    client.generate.side_effect = lambda *args: generation.copy()
                    client.metrics.side_effect = ["", after, after, after]
                    code = workload.main()
                record = json.loads(next(Path(directory).glob("*.json")).read_text())
                self.assertEqual(record["status"], expected)
                self.assertEqual(code, 0 if expected == "complete" else 1)
                self.assertTrue(record["trials"][0]["results"]["R"]["l3_diagnostic_miss"])

    def test_storage_dir_requires_localhost(self):
        args = self._args("--dry-run", "--storage-dir", "/tmp/hicache", "--host", "10.0.0.1")
        with self.assertRaises(ValueError):
            workload.validate_args(args)

    def test_storage_dir_snapshot_lists_only_pages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "a.bin").write_bytes(b"x" * 10)
            (root / "b.bin.tmp.1.2.abc").write_bytes(b"y" * 5)
            (root / "notes.txt").write_text("ignore me")
            entries = workload.storage_dir_snapshot(root)
        self.assertIsNotNone(entries)
        names = [e["name"] for e in entries]
        self.assertEqual(names, ["a.bin", "b.bin.tmp.1.2.abc"])
        self.assertEqual(entries[0]["size"], 10)
        self.assertIsNone(workload.storage_dir_snapshot(root / "missing"))

    def test_jsonable_args_serializes_paths(self):
        args = argparse.Namespace(
            storage_dir=Path("/tmp/hicache"),
            output_dir=Path("results"),
            port=30000,
            storage_backend=None,
        )
        dumped = json.dumps(workload.jsonable_args(args))
        self.assertIn('"/tmp/hicache"', dumped)
        self.assertIn('"results"', dumped)

    def test_bin_bytes_growth(self):
        before = [{"name": "a.bin", "size": 100, "mtime": 0.0}]
        after = before + [{"name": "b.bin", "size": 50, "mtime": 1.0}]
        self.assertEqual(workload.bin_bytes_growth(before, after), 50)
        self.assertIsNone(workload.bin_bytes_growth(None, after))

    def _failed_record(self):
        return {
            "phases": {"W": [{"rid": "W"}]},
            "metrics": {
                "counters_before": {"sglang:backuped_tokens_total": 0.0},
                "stage_counters": {},
            },
        }

    def test_classify_config_failure(self):
        self.assertEqual(
            workload.classify_failure(RuntimeError("bad"), {"phases": {}}),
            "config",
        )

    def test_classify_not_backed_up(self):
        record = self._failed_record()
        record["metrics"]["stage_counters"] = {
            "post_write": {"sglang:backuped_tokens_total": 0.0},
            "post_evict": {"sglang:backuped_tokens_total": 0.0},
        }
        self.assertEqual(
            workload.classify_failure(
                RuntimeError("未形成足够的分层命中"), record
            ),
            "not_backed_up",
        )

    def test_classify_generation_error_does_not_blame_the_cache(self):
        record = self._failed_record()
        self.assertEqual(
            workload.classify_failure(workload.GenerationError("abort"), record), "unknown"
        )

    def test_classify_counts_pages_written_before_eviction(self):
        record = self._failed_record()
        pages = [{"name": "a.bin", "size": 4096}]
        record["storage_snapshots"] = {"pre_write": [], "post_write": pages, "post_evict": pages}
        self.assertEqual(workload.classify_failure(RuntimeError("miss"), record), "index_evicted")

    def test_classify_index_evicted(self):
        record = self._failed_record()
        record["metrics"]["stage_counters"] = {
            "post_write": {"sglang:backuped_tokens_total": 4096.0},
            "post_evict": {"sglang:backuped_tokens_total": 8192.0},
            "post_measure": {"sglang:load_back_tokens_total": 0.0},
        }
        self.assertEqual(
            workload.classify_failure(
                RuntimeError("未形成足够的分层命中"), record
            ),
            "index_evicted",
        )

    def test_classify_storage_read_failed(self):
        record = self._failed_record()
        self.assertEqual(
            workload.classify_failure(
                RuntimeError("Short read for key"), record
            ),
            "storage_read_failed",
        )

    def test_classify_transfer_anomaly(self):
        record = self._failed_record()
        record["metrics"]["stage_counters"] = {
            "post_write": {"sglang:backuped_tokens_total": 4096.0},
            "post_evict": {"sglang:backuped_tokens_total": 4096.0},
            "post_measure": {"sglang:load_back_tokens_total": 100.0},
        }
        self.assertEqual(
            workload.classify_failure(RuntimeError("x"), record),
            "transfer_anomaly",
        )


if __name__ == "__main__":
    unittest.main()
