import importlib.util
import io
import json
import tempfile
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

_CLIENT_PATH = Path(__file__).resolve().parents[1] / "repro-49221" / "workload.py"
_SPEC = importlib.util.spec_from_file_location("admission_workload", _CLIENT_PATH)
client = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(client)


class BenchmarkOutputTest(unittest.TestCase):
    def test_profile_parameter_stays_out_of_results_and_diagnostics(self):
        marker = uuid.uuid4().hex
        for failed in (False, True):
            with self.subTest(failed=failed), tempfile.TemporaryDirectory() as directory:
                def run(args, record, failed=failed):
                    self.assertTrue(args.profile_admin_key == marker)
                    if failed:
                        raise RuntimeError(f"invalid header: {marker}")

                output = io.StringIO()
                argv = [
                    "workload.py", "--sglang-commit", "a" * 40, "--output-dir", directory,
                    "--profile-admin-key", marker,
                ]
                with (
                    patch("sys.argv", argv),
                    patch.object(client.workload, "local_gpu_inventory", return_value=None),
                    patch.object(client, "run_phases", run),
                    redirect_stdout(output),
                    redirect_stderr(output),
                ):
                    self.assertEqual(client.main(), int(failed))
                raw = next(Path(directory).glob("results-*.json")).read_text()
                self.assertFalse(marker in raw or marker in output.getvalue())
                record = json.loads(raw)
                self.assertNotIn("profile_admin_key", record["args"])
                self.assertEqual(record["args"]["output_dir"], directory)
                self.assertEqual(record["status"], "failed" if failed else "complete")

    def test_repeated_timestamp_preserves_both_results(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            argv = ["workload.py", "--sglang-commit", "a" * 40, "--output-dir", directory]
            with (
                patch("sys.argv", argv),
                patch.object(client, "datetime") as clock,
                patch.object(client.workload, "local_gpu_inventory", return_value=None),
                patch.object(client, "run_phases", side_effect=[RuntimeError("offline"), None]),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()),
            ):
                clock.now.return_value = now
                self.assertEqual(client.main(), 1)
                self.assertEqual(client.main(), 0)
            statuses = [json.loads(f.read_text())["status"]
                        for f in Path(directory).glob("results-*.json")]
            self.assertCountEqual(statuses, ["failed", "complete"])


class PhaseTest(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.api.get_json.return_value = {}
        self.api.tokenize.return_value = ([1, 2], 128)
        self.api.metrics.return_value = "sglang:load_back_tokens_total 12\n"
        self.api.generate.return_value = {
            "rid": "probe",
            "ttft_s": 0.25,
            "cached_tokens_details": {"device": 0, "host": 0, "storage": 0},
        }
        self.record = {"run_id": "fixture", "phases": []}

    def run_phases(self):
        argv = [
            "workload.py", "--sglang-commit", "a" * 40, "--requests", "1",
            "--prefix-tokens", "8", "--drain-timeout", "0", "--pre-flush-sleep", "0",
            "--profile-start-phase", "seed", "--profile-end-phase", "serial",
        ]
        with (
            patch("sys.argv", argv),
            patch.dict(client._PHASE_SETS, judgment=[("seed", 1), ("serial", 1)]),
            patch.object(client, "AdminAwareClient", return_value=self.api),
            patch.object(client.workload, "validate_configuration"),
            redirect_stdout(io.StringIO()),
        ):
            args = client.parse_args()
            client.validate_args(args)
            client.run_phases(args, self.record)

    def profile_calls(self):
        return [call.args[0].split("/")[-1] for call in self.api.session.post.call_args_list]

    def test_normal_profile_stops_once_and_records_baseline(self):
        self.run_phases()
        self.assertEqual(self.profile_calls(), ["start_profile", "stop_profile"])
        for phase in self.record["phases"]:
            self.assertEqual(phase["counters_before"]["sglang:load_back_tokens_total"], 12)

    def test_generation_failure_stops_active_profile(self):
        self.api.generate.side_effect = RuntimeError("stream failed")
        with self.assertRaisesRegex(RuntimeError, "stream failed"):
            self.run_phases()
        self.assertEqual(self.profile_calls(), ["start_profile", "stop_profile"])
        self.assertEqual([e["event"] for e in self.record["profile_events"]], ["start", "stop"])

    def test_failed_start_does_not_stop_another_profile(self):
        self.api.session.post.return_value.raise_for_status.side_effect = RuntimeError("busy")
        with self.assertRaisesRegex(RuntimeError, "busy"):
            self.run_phases()
        self.assertEqual(self.profile_calls(), ["start_profile"])

    def test_stop_failure_is_not_retried(self):
        self.api.session.post.side_effect = [Mock(), RuntimeError("stop timeout")]
        with self.assertRaisesRegex(RuntimeError, "stop timeout"):
            self.run_phases()
        self.assertEqual(self.profile_calls(), ["start_profile", "stop_profile"])
        self.assertEqual([e["event"] for e in self.record["profile_events"]], ["start"])

    def test_invalid_times_and_profile_ranges(self):
        for options in (
            ["--timeout", "0"],
            ["--drain-timeout", "inf"],
            ["--pre-flush-sleep", "nan"],
            ["--profile-start-phase", "serial"],
            ["--profile-start-phase", "serial", "--profile-end-phase", "seed"],
        ):
            with self.subTest(options=options), patch(
                "sys.argv", ["workload.py", "--sglang-commit", "b" * 40, *options]
            ), self.assertRaises(ValueError):
                client.validate_args(client.parse_args())

    def test_cold_probe_must_be_cold(self):
        self.api.generate.return_value["cached_tokens_details"]["host"] = 3
        with self.assertRaisesRegex(RuntimeError, "冷 prefill"):
            self.run_phases()
        self.assertEqual(self.record["cold_probe"]["cached_tokens_details"]["host"], 3)


if __name__ == "__main__":
    unittest.main()
