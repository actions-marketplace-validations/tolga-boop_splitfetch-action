import json
import unittest
from pathlib import Path
from unittest.mock import patch

from splitfetch import check_workflow, estimate_task_cost, exact_float


class Checker(unittest.TestCase):
    def setUp(self):
        self.plan = json.loads(Path("workflow.json").read_text())

    def test_retries(self):
        r = check_workflow(self.plan)
        self.assertEqual(
            [r[k] for k in ("decision", "normalUSD", "maximumUSD", "affordableJobs")],
            ["block", "16.00", "44.00", "454"],
        )
        self.plan["budgetUSD"] = "44"
        self.assertEqual(check_workflow(self.plan)["decision"], "pass")

    def test_bad(self):
        for key, val in [
            ("budgetUSD", -1),
            ("jobs", True),
            ("steps", []),
            ("retries", 101),
            ("extra", 0),
        ]:
            self.assertEqual(
                check_workflow({**self.plan, key: val})["decision"], "unknown"
            )

    def test_recovery(self):
        plan = {"jobs": 1000, "budgetUSD": 20, "steps": [{"calls": 1, "unitUSD": 0.01}]}
        result = check_workflow(plan)
        self.assertEqual(result["maximumUSD"], "10.00")
        self.assertEqual(len(result["adjustments"]), 4)
        self.assertNotIn("retries", plan)
        self.assertNotIn("retries", plan["steps"][0])
        self.assertEqual(
            check_workflow({**plan, "retries": None})["decision"], "unknown"
        )
        for bad in (
            None,
            False,
            -1,
            1e-10,
            0.00000000100000000001,
            float("inf"),
            float("nan"),
            0.1 + 0.2,
        ):
            self.assertEqual(
                check_workflow({**plan, "budgetUSD": bad})["decision"], "unknown"
            )
        for value in ("1e-500", "0.00000000100000000000000000001"):
            with self.assertRaises(ValueError):
                exact_float(value)

    def test_tasks(self):
        model = {
            "id": "model:gpt-5.5",
            "inputUSD": 5,
            "outputUSD": 30,
            "checked": 1,
            "url": "https://openrouter.ai/openai/gpt-5.5",
            "baseThrough": 800,
            "maxOutput": 200,
            "context": 1000,
        }
        tool = {
            "id": "tool:litescrape:google-search:requests",
            "checked": 1,
            "source": "https://agents.litescrape.com/manifest.json",
            "plan": "credit",
            "unit": "request",
            "priceUSD": "0.000150",
            "unitSize": 1,
            "minimumUSD": "0.01",
        }
        feed = {"models": [model], "tools": [tool]}
        r = estimate_task_cost("web_research", 1000, 20, feed=feed, now=1)
        self.assertEqual(
            (r["normalUSD"], r["oneRetryUSD"], r["decision"]),
            ("10.30", "20.60", "pass"),
        )
        self.assertEqual(
            check_workflow(r["plan"], feed, now=1)["maximumUSD"], r["maximumUSD"]
        )
        self.assertEqual(
            estimate_task_cost("web_research", 1000, 20, feed=feed, now=1, retries=1)[
                "decision"
            ],
            "block",
        )
        self.assertEqual(
            estimate_task_cost("web_research", 1000, 20, feed=feed, now=7200001)[
                "decision"
            ],
            "unknown",
        )
        with patch("splitfetch.fetch_rates", return_value=[]) as fetch:
            for task, kw in [
                ("private", {}),
                ("web_search", {"input": 3}),
                ("web_search", {"prompt": "private"}),
                ("web_research", {"model": "private"}),
                ("web_search", {"retries": None}),
            ]:
                self.assertEqual(
                    estimate_task_cost(task, 1, 1, **kw)["decision"], "unknown"
                )
            fetch.assert_not_called()
            self.assertEqual(
                estimate_task_cost("web_search", 1, 1)["decision"], "unknown"
            )
            fetch.assert_called_once_with("tool")

    def test_quotes(self):
        plan = json.loads(Path("live.json").read_text())
        tool, model = plan["steps"]
        tool["snapshot"] = {
            "id": tool["tool"],
            "source": "https://agents.litescrape.com/manifest.json",
            "unit": "request",
            "unitSize": 1000,
            "priceUSD": "0.15",
            "minimumUSD": "0.01",
            "plan": "credit",
            "checked": 1,
        }
        model["snapshot"] = {
            "id": model["model"],
            "url": "https://openrouter.ai/openai/gpt-5.5",
            "inputUSD": 5,
            "outputUSD": 30,
            "context": 1000,
            "maxOutput": 200,
            "baseThrough": 800,
            "checked": 1,
        }
        self.assertEqual(check_workflow(plan, now=1)["maximumUSD"], "21.20")
        self.assertEqual(check_workflow(plan, now=7200001)["decision"], "unknown")
        with patch("splitfetch.fetch_rates", return_value=[]):
            self.assertEqual(
                check_workflow(plan, refresh=True, now=1)["decision"], "unknown"
            )
        model["input"] = 801
        self.assertEqual(check_workflow(plan, now=1)["decision"], "unknown")
