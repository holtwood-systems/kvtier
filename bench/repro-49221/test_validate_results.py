import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import workload


_CLI = Path(__file__).with_name("validate_results.py")
_MARKER = "synthetic-private-field"
_METRIC = 'sglang:storage_prefetch_unfulfilled_tokens_total{reason="host_capacity"}'
_ACK = "sglang:backuped_tokens_total"
_PLANS = {
    "judgment": [("seed", 1), ("serial", 1), ("burst16-a", 16), ("burst16-b", 16),
                 ("burst32", 32), ("repeat32-a", 32), ("repeat32-b", 32)],
    "gradient": [("seed", 1), ("serial", 1), ("burst4", 4), ("burst8", 8),
                 ("burst16", 16), ("burst32", 32)],
}


def request(rid, salt, storage):
    return {
        "rid": rid, "cache_salt": salt, "input_token_count": 8, "prompt_tokens": 8,
        "output_token_events": 1, "completion_tokens": 1, "cached_tokens": 0,
        "cached_tokens_details": {"device": 0, "host": 0, "storage": storage},
        "ttft_s": 0.25 if storage else 0.75, "total_s": 1,
    }


def package(plan="judgment"):
    phases = []
    for i, (name, concurrency) in enumerate(_PLANS[plan]):
        phases.append({
            "phase": name, "concurrency": concurrency, "wall_s": 2.5,
            "requests": [request(name + "-0", "first", 0), request(name + "-1", "second", 4)],
            "summary": {
                "n": 2, "ttft_median_s": 0.5, "ttft_mean_s": 0.5, "cached_tokens_sum": 0,
                "cached_tokens_median": 0, "storage_hit_requests": 1, "storage_tokens_sum": 4,
            },
            "counters_before": {_METRIC: 2 * i, _ACK: 8 * i},
            "counters_after": {_METRIC: 2 * i + 2, _ACK: 8 * (i + 1)},
            "unfulfilled_deltas": {"host_capacity": 2},
            "drain": {"converged": True, "acked": 8 * (i + 1), "enqueued": 8 * (i + 1)},
        })
    return {
        "schema_version": 1, "benchmark": "sglang-hicache-admission-shortfall",
        "run_id": _MARKER, "status": "complete", "phases": phases,
        "args": {
            "sglang_commit": "a" * 40, "phase_set": plan, "requests": 2, "prefix_tokens": 8,
            "max_new_tokens": 1, "expected_storage_backend": "file",
            "profile_start_phase": "serial", "profile_end_phase": "burst32",
        },
        "server": {
            "tp_size": 1, "dp_size": 1, "pp_size": 1, "attn_cp_size": 1,
            "speculative_algorithm": None, "enable_hierarchical_cache": True,
            "enable_metrics": True, "enable_cache_report": True,
            "hicache_host_memory_mode": "cache", "hicache_storage_backend": "file",
            "hicache_write_policy": "write_through", "memory_usage": {"token_capacity": 512},
        },
        "profile_events": [
            {"event": "start", "phase": "serial", "t": 1},
            {"event": "stop", "phase": "burst32", "t": 2},
        ],
        "cold_probe": request("probe", "cold", 0),
    }


class AdmissionAuditTest(unittest.TestCase):
    def audit(self, record, expected=0):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / (_MARKER + " with spaces.json")
            if record is not None:
                raw = record if isinstance(record, bytes) else json.dumps(record).encode()
                path.write_bytes(raw)
            result = subprocess.run(
                [sys.executable, "-I", "-S", str(_CLI), str(path)],
                capture_output=True, text=True, timeout=10,
            )
            if record is not None:
                self.assertEqual(path.read_bytes(), raw)
        self.assertNotIn(_MARKER, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.returncode, expected, result.stderr)
        if expected:
            self.assertEqual(result.stdout, "")
            self.assertTrue(result.stderr.strip())
            return result.stderr
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def reject_changes(self, cases):
        for path, value in cases:
            with self.subTest(path=path, value=value):
                data = package()
                obj = data
                keys = path.split(".")
                for key in keys[:-1]:
                    obj = obj[int(key) if key.isdigit() else key]
                obj[keys[-1]] = value
                self.audit(data, 2)

    def test_both_plans_recompute_storage_separately_from_cached(self):
        for plan, phases in _PLANS.items():
            with self.subTest(plan=plan):
                data = package(plan)
                data["phases"][0]["summary"]["ttft_mean_s"] += 1e-13
                report = self.audit(data)
                self.assertEqual(report["status"], "complete")
                self.assertEqual(report["limitations"], [])
                self.assertEqual([p["phase"] for p in report["phases"]], [p[0] for p in phases])
                for row in report["phases"]:
                    self.assertEqual(row["n"], 2)
                    self.assertEqual(row["storage_hit_rate"], 0.5)
                    self.assertEqual(row["storage_tokens_sum"], 4)
                    self.assertEqual(row["ttft_median_s"], 0.5)
                    self.assertEqual(row["unfulfilled_deltas"], {"host_capacity": 2})

    def test_invalid_input_and_identity(self):
        raw = json.dumps(package()).encode()
        for bad in (None, b"{", b"\xff", [1], b'{"a":0,"a":1}', b"NaN",
                    b'{"status":"failed",' + raw[1:], b'{"extra":NaN,' + raw[1:]):
            self.audit(bad, 2)
        self.reject_changes([
            ("schema_version", True), ("benchmark", "sglang-hicache-l2-single-gpu"),
            ("status", "running"), ("status", "failed"), ("run_id", " "),
            ("args.profile_admin_key", _MARKER), ("args.profile_admin_key", None),
            ("args.sglang_commit", "x" * 40), ("args.phase_set", []), ("args.requests", 0),
            ("args.prefix_tokens", True), ("args.max_new_tokens", 0),
        ])

    def test_failed_does_not_require_finished_phases_or_echo_error(self):
        data = package()
        data.update(status="failed", error=_MARKER, phases=[], profile_events=[])
        self.assertIn("failed", self.audit(data, 1))
        data["args"]["profile_admin_key"] = _MARKER
        self.audit(data, 2)

    def test_invalid_server(self):
        self.reject_changes([
            ("server.tp_size", True), ("server.pp_size", 2), ("server.enable_metrics", 1),
            ("server.enable_cache_report", False), ("server.speculative_algorithm", "EAGLE"),
            ("server.memory_usage.token_capacity", 0), ("server.hicache_host_memory_mode", ""),
            ("server.hicache_write_policy", "selective"), ("server.hicache_storage_backend", None),
        ])

    def test_phase_contract(self):
        p = package()["phases"]
        self.reject_changes([
            ("phases", p[:-1]), ("phases", p[::-1]), ("phases.1.phase", "seed"),
            ("phases.1.concurrency", True), ("phases.2.concurrency", 2),
            ("phases.1.requests", p[1]["requests"][:1]), ("phases.0.wall_s", 0),
            ("phases.2.requests", p[2]["requests"][::-1]),
        ])

    def test_request_contract(self):
        self.reject_changes([("phases.1.requests.1." + name, value) for name, value in [
            ("rid", "seed-1"), ("cache_salt", "first"), ("cache_salt", "third"),
            ("input_token_count", 9), ("prompt_tokens", 0), ("output_token_events", True),
            ("completion_tokens", 0), ("ttft_s", 0), ("total_s", 0.125),
            ("ttft_s", float("nan")), ("total_s", float("inf")), ("cached_tokens", 9),
            ("cached_tokens_details.host", -1), ("cached_tokens_details.device", True),
            ("cached_tokens_details.host", 5), ("cached_tokens_details.storage", 0),
        ]])
        self.reject_changes([
            ("phases.0.requests.0.cached_tokens", 1), ("cold_probe.cache_salt", "second"),
            ("cold_probe.rid", "serial-0"), ("cold_probe.cached_tokens_details.storage", 1),
            ("cold_probe.cached_tokens", 1),
        ])

    def test_every_summary_field_is_recomputed(self):
        self.reject_changes([("phases.0.summary." + name, value + 1)
                             for name, value in package()["phases"][0]["summary"].items()])
        self.reject_changes([("phases.0.summary.n", 2.0), ("phases.0.summary.storage_hit_requests", True)])

    def test_bad_counters(self):
        self.reject_changes([
            ("phases.0.counters_before", None), ("phases.0.counters_after", {}),
            ("phases.1.counters_after", {_METRIC: 1}), ("phases.0.counters_after", {_METRIC: True}),
            ("phases.0.counters_before", {_METRIC: -1}), ("phases.0.unfulfilled_deltas", {}),
            ("phases.0.unfulfilled_deltas", {"host_capacity": 3}),
            ("phases.0.unfulfilled_deltas", {"host_capacity": 2, _MARKER: 0}),
            ("phases.0.drain.converged", 1), ("phases.0.drain.acked", False),
            ("phases.1.drain.acked", 150000), ("phases.1.drain.acked", 1),
        ])
        data = package()
        data["phases"][1]["counters_before"][_METRIC] = 0
        data["phases"][1]["unfulfilled_deltas"]["host_capacity"] = 4
        self.audit(data, 2)

    def test_aggregate_overflow_is_a_format_error(self):
        data = package()
        last = data["phases"][-1]
        for name in ("new_a", "new_b"):
            last["counters_after"][_METRIC.replace("host_capacity", name)] = 1e308
            last["unfulfilled_deltas"][name] = 1e308
        self.audit(data, 2)

    def test_new_counter_and_unknown_reason_do_not_leak_labels(self):
        data = package()
        del data["phases"][0]["counters_before"][_METRIC]
        last = data["phases"][-1]
        last["counters_after"][_METRIC.replace("host_capacity", _MARKER)] = 5
        last["unfulfilled_deltas"][_MARKER] = 5
        report = self.audit(data)
        self.assertEqual(report["phases"][-1]["other_unfulfilled_tokens"], 5)
        self.assertTrue(report["limitations"])
        last["unfulfilled_deltas"][_MARKER] = 1
        self.audit(data, 2)

    def test_missing_snapshots_do_not_become_zero(self):
        data = package()
        del data["phases"][0]["counters_before"]
        self.assertIn("phases[0].counters_before", self.audit(data, 2))

    def test_valid_absence_of_path_or_metrics_limits_interpretation(self):
        for reason in ("serial", "drain", "reason", "acked"):
            with self.subTest(reason=reason):
                data = package()
                phase = data["phases"][1]
                if reason == "serial":
                    phase["requests"][1]["cached_tokens_details"]["storage"] = 0
                    phase["summary"].update(storage_hit_requests=0, storage_tokens_sum=0)
                elif reason == "drain":
                    phase["drain"] = {"converged": False}
                elif reason == "acked":
                    phase["drain"]["acked"] = 9
                else:
                    for p in data["phases"]:
                        del p["counters_before"][_METRIC], p["counters_after"][_METRIC]
                        p["unfulfilled_deltas"] = {}
                report = self.audit(data)
                self.assertIn(reason, " ".join(report["limitations"]))
                if reason == "acked":
                    self.assertTrue(report["phases"][1]["drain_converged"])
                    self.assertFalse(report["phases"][1]["backup_caught_up"])

    def test_profile_boundaries(self):
        self.reject_changes([
            ("args.profile_end_phase", None), ("args.profile_start_phase", "repeat32-a"),
            ("profile_events", package()["profile_events"][:1]),
            ("profile_events.0.event", "stop"), ("profile_events.1.phase", "seed"),
            ("profile_events.1.t", 0.5),
        ])
        data = package()
        data["args"].update(profile_start_phase=None, profile_end_phase=None)
        self.audit(data, 2)
        del data["profile_events"]
        self.audit(data)

    def test_collect_and_audit_offline(self):
        with tempfile.TemporaryDirectory() as directory:
            argv = [
                "workload.py", "--sglang-commit", "a" * 40, "--requests", "2",
                "--prefix-tokens", "8", "--drain-timeout", "0", "--pre-flush-sleep", "0",
                "--output-dir", directory, "--profile-start-phase", "serial",
                "--profile-end-phase", "serial",
            ]
            server = package()["server"]
            server["internal_states"] = [{"memory_usage": server.pop("memory_usage")}]
            with (
                patch("sys.argv", argv),
                patch.object(workload, "AdminAwareClient") as client,
                patch.object(workload.workload, "local_gpu_inventory", return_value=None),
                redirect_stdout(io.StringIO()),
            ):
                api = client.return_value
                api.get_json.side_effect = [server, {}]
                api.tokenize.return_value = ([1, 2], 128)
                api.metrics.return_value = _METRIC + " 0\n"
                api.generate.side_effect = lambda ids, salt, rid, n: request(
                    rid, salt, 0 if rid.startswith("cold-") else 4
                )
                self.assertEqual(workload.main(), 0)
            result = next(Path(directory).glob("results-*.json"))
            report = self.audit(result.read_bytes())
            self.assertEqual(report["phases"][1]["storage_hit_rate"], 1)
            self.assertIn("drain", " ".join(report["limitations"]))


if __name__ == "__main__":
    unittest.main()
