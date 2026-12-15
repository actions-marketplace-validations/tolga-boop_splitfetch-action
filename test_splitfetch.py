import json
import unittest
from pathlib import Path
from unittest.mock import patch

from splitfetch import check_workflow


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
            ("budgetUSD", 3),
            ("jobs", True),
            ("steps", []),
            ("retries", 101),
            ("extra", 0),
        ]:
            self.assertEqual(
                check_workflow({**self.plan, key: val})["decision"], "unknown"
            )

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
