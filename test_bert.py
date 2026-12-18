"""Offline regression tests. Run python3 -m unittest -v test_bert on the tester."""
import io
import json
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from fit_bert_tmp import FitData
from run_bert import BERT


def eye():
    # Two triangular error peaks, 225 taps apart.
    return [max(0, 30 - min(abs(i - 100), abs(i - 325))) * 1000000
            for i in range(511)]


class TestBert(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(redirect_stdout(io.StringIO()))
        stack.enter_context(patch.object(Path, "home", return_value=self.home))
        stack.enter_context(patch("Test.time.sleep"))

    def run_scans(self, scans, serial="320SCFFH4020002"):
        # Exercise the real scan writer, fit, retries and JSON handoff.
        with patch("run_bert.Wagon") as wagon:
            hardware = wagon.return_value
            hardware.ntx = 8
            hardware.scan.side_effect = scans
            conn = Mock()
            test = BERT(conn, serial, "offline")
            self.assertEqual(hardware.scan.call_count, len(scans))
            messages = [call[0][0] for call in conn.send.call_args_list]
            self.assertEqual(messages.count("Done."), 1)
            self.assertEqual(json.loads(messages[messages.index("Done.") + 1]), test.results)
            return test

    def test_noise_does_not_move_peaks(self):
        noisy = eye()
        noisy[132] = 4
        noisy[283:291] = [1000000] * 8
        scan = [noisy] + [eye()] * 7
        test = self.run_scans([scan])
        self.assertTrue(test.passed)
        results = list(test.data['test_data'].values())
        self.assertEqual(results[0], results[1])
        saved = list(self.home.rglob("attempt-1.csv"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].read_text().splitlines()[132].split()[1], "4")

    def test_real_midpoint_error_is_retained(self):
        raw = eye()
        fit = FitData.__new__(FitData)
        fit.iskip = 1

        def measure():
            return fit.do_fit(1, {"xdata": list(range(511)), "ydata": raw[:]})

        mid = measure()["Midpoint"]
        raw[mid] = 1
        result = measure()
        self.assertEqual(result["Midpoint Errors"], 1)
        self.assertTrue(self.thresholds().failure_reason(result))

    @staticmethod
    def thresholds():
        obj = BERT.__new__(BERT)
        obj.passing_criteria = {"min_fit_eo": 150, "max_midpoint_errors": 0}
        return obj

    def test_thresholds(self):
        check = self.thresholds().failure_reason
        for width, errors, passed in [(150, 0, True), (149, 0, False),
                                      (200, 1, False), (200, -1, False)]:
            self.assertEqual(not check({"Eye Opening": width, "Midpoint Errors": errors}), passed)

    def test_persistent_no_zero_stops_at_two(self):
        bad = [eye()] * 7 + [[123] * 511]
        test = self.run_scans([bad, bad])
        self.assertFalse(test.passed)
        saved = sorted(self.home.rglob("attempt-*.json"))
        self.assertEqual(len(saved), 2)
        record = json.loads(saved[-1].read_text())
        name = test.cable_config['link_names'][7]
        self.assertEqual(record["persistent_no_zero"], [name])
        self.assertEqual(record["test_data"][name]["Minimum Errors"], 123)
        self.assertIn("No zero-error delay", record["failures"][name])

    def test_failures_on_different_links_do_not_combine(self):
        bad = [[123] * 511]
        good = [eye()] * 7
        test = self.run_scans([bad + good, good + bad, bad + good])
        self.assertFalse(test.passed)
        self.assertEqual(len(list(self.home.rglob("attempt-*.csv"))), 3)

    def test_fit_failure_can_recover_on_third_attempt(self):
        flat = [[0] * 511] + [eye()] * 7
        test = self.run_scans([flat, flat, [eye()] * 8])
        self.assertTrue(test.passed)
        first = json.loads(next(self.home.rglob("attempt-1.json")).read_text())
        self.assertIn("Fewer than two", next(iter(first["failures"].values())))

    def test_fbh_only_uses_five_links(self):
        scan = [eye()] * 5 + [[500] * 511] * 3
        test = self.run_scans([scan], "320SCFBH4020113")
        self.assertTrue(test.passed)
        self.assertEqual(len(test.data['test_data']), 5)

    def test_missing_column_fails_and_retries(self):
        partial = [eye()] * 7
        test = self.run_scans([partial] * 3)
        self.assertFalse(test.passed)
        name = test.cable_config['link_names'][7]
        self.assertEqual(test.data["test_data"][name]["Failure Reason"], "Missing scan column")

    def test_repeat_runs_keep_separate_archives(self):
        for _ in range(2):
            self.run_scans([[eye()] * 8])
        self.assertEqual(len(list(self.home.rglob("attempt-1.csv"))), 2)
