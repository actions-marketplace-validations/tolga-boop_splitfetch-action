import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import splitfetch as sf

GOAL = "Check the forecast for an outdoor event in West Palm Beach on Saturday. If it looks like rain, find me three local tent rental companies."


class SellerPlanner(unittest.TestCase):
    def setUp(self):
        self.now = time.time_ns() // 1000000
        self.rows = []
        for service, rate, size in [
            ("myradar:forecast:requests", "0.020000", 100),
            ("litescrape:google-maps:requests", "0.000150", 1),
            ("openwebninja:local-business-data:requests", "0.030000", 10),
            ("unsiloed:extract:pages", "0.012500", 1),
            ("addressverify:address-lookup-basic:requests", "0.040000", 1),
            ("vimmerse:image:credits", "28.000000", 1000),
        ]:
            _, domain, plan, unit = sf.TOOLS[service.split(":")[0]]
            self.rows.append(
                {
                    "id": "tool:" + service,
                    "source": "https://agents." + domain + "/manifest.json",
                    "checked": self.now,
                    "unitSize": size,
                    "priceUSD": rate,
                    "plan": plan,
                    "unit": unit,
                    "minimumUSD": "0.01",
                }
            )
        self.feed = {"tools": self.rows}
        self.request = {"goal": GOAL, "jobs": 1000, "budgetUSD": 0.30}

    def test_local_discovery_and_price_ranking(self):
        r = sf.discover_sellers(GOAL, self.feed)
        self.assertEqual(r["status"], "matched")
        self.assertEqual(
            [c["seller"] for c in r["matches"][1]["candidates"]],
            ["Litescrape", "OpenWeb Ninja"],
        )
        self.assertNotIn("West Palm", json.dumps(r))
        self.assertEqual(len(sf.discover_sellers({}, self.feed)["matches"]), 15)
        self.assertFalse(r["executed"])

    def test_both_paths_and_recheck(self):
        r = sf.assemble_workflow(self.request, self.feed)
        self.assertEqual(r["decision"], "block")
        self.assertEqual(r["steps"][1]["when"]["signal"], "rain_forecast")
        self.assertEqual([s["maximumUSD"] for s in r["scenarios"]], ["0.20", "0.35"])
        self.assertEqual(
            [
                sf.check_workflow(s["plan"], self.feed)["decision"]
                for s in r["scenarios"]
            ],
            ["pass", "block"],
        )
        self.assertEqual(
            r["steps"][1]["parameters"]["query.q"], "{category} in {location}"
        )
        self.assertFalse(r["executed"])
        self.assertEqual(
            sf.assemble_workflow(GOAL, self.feed)["decision"], "unbudgeted"
        )

    def test_bindings_and_pinning(self):
        r = sf.assemble_workflow(
            {
                "steps": [
                    {"capability": "extract_pdf", "units": 2},
                    {"capability": "verify_address"},
                ],
                "jobs": 10,
                "budgetUSD": "1",
            },
            self.feed,
        )
        self.assertEqual(r["steps"][1]["inputs"]["address"], "step1.address")
        self.assertEqual(r["maximumUSD"], "0.65")
        steps = [
            {
                "capability": "local_search",
                "tool": self.rows[2]["id"],
                "calls": 2,
                "retries": 1,
            }
        ]
        r = sf.assemble_workflow(
            {"steps": steps, "budgetUSD": 1, "retries": 1}, self.feed
        )
        self.assertEqual(r["maximumUSD"], "0.024")
        self.assertEqual(r["steps"][0]["seller"], "OpenWeb Ninja")
        missing = sf.assemble_workflow({"steps": steps}, {"tools": self.rows[:2]})
        self.assertEqual(missing["decision"], "unknown")

    def test_no_silent_free_or_unbilled_work(self):
        for field, value in [
            ("priceUSD", "0"),
            ("checked", self.now - 7200000),
            ("source", "https://example.org"),
            ("unitSize", 2),
        ]:
            rows = [dict(self.rows[0], **{field: value}), *self.rows[1:]]
            self.assertEqual(
                sf.assemble_workflow(self.request, {"tools": rows}, now=self.now)[
                    "decision"
                ],
                "unknown",
            )
        self.assertEqual(
            sf.assemble_workflow("Generate an image", self.feed)["decision"], "unknown"
        )
        self.assertEqual(
            sf.assemble_workflow(
                {"steps": [{"capability": "generate_image", "units": 4}]}, self.feed
            )["maximumUSD"],
            "0.112",
        )

    def test_reject_unknown_and_private_requests_before_access(self):
        with patch("splitfetch.fetch_rates") as fetch:
            for request in [
                "Email me at a@example.net",
                "Check weather and book a hotel",
                "If it snows, find tent rentals",
                "Check weather. Paint my house.",
                "Check weather and delete that",
                {"goal": GOAL, "steps": []},
                {"goal": GOAL, "extra": "SECRET"},
                {"steps": [{"capability": "forecast", "when": "rain_forecast"}]},
            ]:
                r = sf.assemble_workflow(request)
                self.assertEqual(r["decision"], "unknown")
                self.assertNotIn("SECRET", str(r))
            fetch.assert_not_called()

    def test_action_only_exposes_known_fields_and_requires_cap(self):
        with tempfile.TemporaryDirectory() as d:
            output = Path(d) / "outputs"
            plan = Path(d) / "plan.json"
            env = {
                "GITHUB_WORKSPACE": d,
                "GITHUB_OUTPUT": str(output),
                "PLAN_FILE": "plan.json",
            }
            for mode, request, refresh, rc in [
                ("discover", {"goal": GOAL}, "true", 0),
                ("assemble", self.request, "true", 1),
                ("assemble", dict(self.request, budgetUSD=1), "true", 0),
                ("assemble", {"goal": GOAL}, "true", 2),
                ("assemble", self.request, "false", 2),
                ("invalid", self.request, "true", 2),
            ]:
                plan.write_text(json.dumps(request))
                output.write_text("")
                with (
                    patch.dict(
                        os.environ, dict(env, REFRESH=refresh, SELLER_MODE=mode)
                    ),
                    patch.object(sys, "argv", ["splitfetch", "--action"]),
                    patch("splitfetch.fetch_rates", return_value=self.rows) as fetch,
                    patch("sys.stdout", new_callable=io.StringIO) as out,
                ):
                    self.assertEqual(sf.main(), rc)
                    self.assertNotIn("Palm Beach", output.read_text() + out.getvalue())
                    if rc == 2:
                        fetch.assert_not_called()
                    elif mode == "assemble":
                        self.assertIn(
                            'pathCosts={"condition_false":"0.20","condition_true":"0.35"}',
                            output.read_text(),
                        )
                    else:
                        self.assertIn("status=matched", output.read_text())
                    if rc != 2:
                        self.assertIn("sellerTools=", output.read_text())
                        fetch.assert_called_once_with("tool")
