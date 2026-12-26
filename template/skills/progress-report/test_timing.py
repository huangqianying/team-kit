"""运行 python3 skills/progress-report/test_timing.py。"""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from timing import snapshot


class Timing(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads(Path(__file__).with_name("timing-example.json").read_text())
        self.report = dict(plan=dict(candidate="M2", batch="B1", stage="release"), issues=[],
                           verdict=dict(check_ok=True, gates_complete=True, selected_covered=True,
                                        history_clear=True, prior_clear=True))

    def test_overlapping_and_forecast(self):
        r = snapshot(self.plan)
        self.assertEqual(r["by_kind_s"]["execution"], (30 + 24 - 19) * 60)
        self.assertEqual(r["observed_union_s"], (8 + 35 + 5) * 60)
        self.assertEqual(r["elapsed_s"], 65 * 60)
        self.assertEqual(r["remaining_s"], 25 * 60)
        self.assertEqual(r["critical_path"], ["M2", "deliver"])
        self.assertEqual(r["next_tasks"], ["M2"])
        self.assertEqual(r["eta"], "2026-12-26T02:35:00+00:00")
        self.assertTrue(r["overrun_risk"])
        self.assertEqual(r["outcome"], "unknown")

    @patch.dict("os.environ", TEAM_LEDGER_UTC_OFFSET="8")
    def test_ledger_and_command(self):
        ref = dict(line=1,item="start")
        ledger = [dict(item="start", version="v1", ts="2026-12-26 09:00")]
        cmd = dict(start="2026-12-26T00:57:00Z", end="2026-12-26T01:02:00Z", exit=1)
        self.plan.update(request=ref, tasks=[dict(id="A", role="se", kind="execution", command=1)])
        r = snapshot(self.plan, ledger, [cmd])
        self.assertEqual(r["elapsed_s"], 68 * 60)
        self.assertEqual(r["tasks"]["A"]["exit"], 1)
        ref["item"] = "wrong"
        with self.assertRaises(ValueError):
            snapshot(self.plan, ledger, [cmd])

    def test_delivery_distinct_from_release(self):
        p = dict(self.plan, tasks=self.plan["tasks"][:4], deployed="2026-12-26T02:00:00Z",
                 ready="2026-12-26T02:05:00Z")
        r = snapshot(p, report=self.report)
        self.assertEqual(r["delivery_s"], 65 * 60)
        self.assertEqual(r["outcome"], "within_budget")
        self.assertIsNone(r["production_s"])
        self.assertFalse(r["authorization"])
        self.assertEqual(snapshot(p)["outcome"], "unknown")
        self.assertEqual(snapshot(p, report=dict(plan=self.report["plan"], issues=[]))["outcome"], "unknown")
        late = dict(p, first_work="2026-12-26T00:20:00Z", production="2026-12-26T03:05:00Z",
                    as_of="2026-12-26T03:05:00Z")
        delayed = snapshot(late, report=self.report)
        self.assertEqual(delayed["outcome"], "missed")
        self.assertEqual(delayed["production_s"], 165 * 60)
        for missing in ("request", "ready", "deployed"):
            self.assertEqual(snapshot(dict(p, **{missing:None}), report=self.report)["outcome"], "unknown")
        self.report["issues"] = ["未核"]
        r = snapshot(p, report=self.report)
        self.assertEqual(r["outcome"], "missed")
        self.assertTrue(r["deployed"])
        self.assertEqual(r["release_evidence"], "rejected")
        self.report["plan"]["candidate"] = "M1"
        with self.assertRaises(ValueError):
            snapshot(p, report=self.report)

    def test_unknown_and_invalid(self):
        self.plan["tasks"][-1].pop("remaining_min")
        self.assertIsNone(snapshot(self.plan)["eta"])
        self.plan["tasks"][-2]["after"] = ["deliver"]
        with self.assertRaises(ValueError):
            snapshot(self.plan)


if __name__ == "__main__":
    unittest.main()
