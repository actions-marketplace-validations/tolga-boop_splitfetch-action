"""SplitFetch workflow cost checker. All totals use integer quadrillionths of USD."""

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from pathlib import Path

SCALE = 10**15
FAMILIES = {
    "gpt": "openai",
    "claude": "anthropic",
    "gemini": "google",
    "grok": "x-ai",
    "deepseek": "deepseek",
}
TOOLS = {
    "litescrape": ("Litescrape", "litescrape.com", "credit", "request"),
    "openwebninja": ("OpenWeb Ninja", "openwebninja.com", "credits", "request"),
    "myradar": ("MyRadar", "myradar.dev", "credits", "request"),
    "addressverify": ("AddressVerify", "addressverify.io", "pay-as-you-go", "request"),
    "unsiloed": ("Unsiloed AI", "unsiloed.ai", "credits", "page"),
    "vimmerse": ("Vimmerse", "vimmerse.net", "credits", "credit"),
}


def require(condition, message="Invalid workflow fields"):
    if not condition:
        raise ValueError(message)


def count(x, low=1, high=1000000):
    require(type(x) is int and low <= x <= high, "Invalid count or limit")
    return x


def dollars(s, tool=False):
    require(
        isinstance(s, str)
        and re.fullmatch(
            r"[0-9]{1,9}(?:\.[0-9]{1,6})?" if tool else r"[0-9]{1,12}(?:\.[0-9]{1,9})?",
            s,
        ),
        "Invalid USD string",
    )
    whole, _, fraction = s.partition(".")
    return int(whole) * SCALE + int(fraction.ljust(15, "0"))


def usd(value):
    whole, part = divmod(value, SCALE)
    return f"{whole}." + f"{part:015d}".rstrip("0").ljust(2, "0")


def rate(value):
    require(type(value) in (float, int) and 0 < value <= 1000000, "Invalid model rate")
    n = round(value * 10**9)
    require(n / 10**9 == value, "Invalid model precision")
    return n


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch_rates(kind):
    require(kind in ("model", "tool"))
    url = f"https://splitfetch.com/api/{kind}-rates"
    with urllib.request.build_opener(NoRedirect()).open(url, timeout=12) as response:
        require(response.status == 200)
        return json.loads(response.read(8000000))[kind + "s"]


def quote(step, kind, feed, now):
    key = step[kind]
    rows = [step.get("snapshot")] if feed is None else feed.get(kind + "s", [])
    require(isinstance(rows, list))
    matches = [r for r in rows if isinstance(r, dict) and r.get("id") == key]
    require(len(matches) == 1, "Price unavailable or duplicated")
    r = matches[0]
    checked = r["checked"]
    require(
        type(checked) is int and now - 7200000 < checked <= now + 30000,
        "Refresh prices",
    )
    if kind == "tool":
        require(re.fullmatch("tool:[a-z0-9]+:[a-z0-9_-]{1,100}:[a-z0-9_-]{1,64}", key))
        provider, domain, plan, unit = TOOLS[key.split(":")[1]]
        source = f"https://agents.{domain}/manifest.json"
        require(
            (r["source"], r["plan"], r["unit"]) == (source, plan, unit),
            "Invalid tool source",
        )
        size = count(r["unitSize"])
        require(size in (1, 10, 100, 1000, 10000, 100000, 1000000))
        base = dollars(r["priceUSD"], True) // size
        require(base > 0)
        cost = base * count(step["units"])
        details = {
            "tool": key,
            "provider": provider,
            "unit": unit,
            "units": step["units"],
            "perUnitUSD": usd(base),
            "minimumUSD": usd(dollars(r["minimumUSD"], True)),
            "plan": plan,
        }
    else:
        require(re.fullmatch("model:[a-z0-9][a-z0-9.-]{1,75}", key))
        slug = key[6:]
        model = FAMILIES[slug.split("-")[0]] + "/" + slug
        source = "https://openrouter.ai/" + model
        require(r["url"] == source, "Invalid model source")
        a, b = count(step["input"]), count(step["output"])
        require(
            a + b <= count(r["context"], 1, 10**9)
            and b <= count(r["maxOutput"], 1, 10**9)
            and a <= count(r["baseThrough"], 1, 10**9),
            "Outside verified model limits",
        )
        cost = a * rate(r["inputUSD"]) + b * rate(r["outputUSD"])
        details = {"providerModel": model}
    return cost, dict(details, source=source, checked=checked, unitUSD=usd(cost))


def exact_float(token):
    """Reject underflow or rounding before a raw JSON amount becomes a float."""
    try:
        number = float(token)
        value = Decimal(token)
        require(
            value.is_finite() and Decimal(str(number)) == value,
            "Quote high-precision USD amounts",
        )
        return number
    except InvalidOperation as exc:
        raise ValueError("Invalid decimal") from exc


def amount_input(value, path, adjustments):
    if type(value) in (int, float):
        d = Decimal(str(value))
        require(
            d.is_finite()
            and 0 <= d < 10**12
            and d.as_tuple().exponent >= -9
            and len(d.normalize().as_tuple().digits) <= 15,
            path + " requires nonnegative USD with at most nine decimal places",
        )
        value = format(d.normalize(), "f") if value else "0"
        adjustments.append(
            {"path": path, "action": "numeric_usd_to_decimal", "value": value}
        )
    dollars(value)
    return value


def retry_input(row, prefix, adjustments):
    if "retries" in row:
        return count(row["retries"], 0, 100)
    adjustments.append(
        {"path": prefix + "retries", "action": "default_zero_retries", "value": 0}
    )
    return 0


def check_workflow(plan, feed=None, *, refresh=False, now=None):
    """Evaluate a plan. now is Unix milliseconds. Refresh replaces all saved rates."""
    try:
        require(
            isinstance(plan, dict)
            and set(plan) - {"retries"} == {"jobs", "budgetUSD", "steps"}
        )
        jobs = count(plan["jobs"])
        adjustments = []
        limit = dollars(amount_input(plan["budgetUSD"], "budgetUSD", adjustments))
        attempts = 1 + retry_input(plan, "", adjustments)
        steps = plan["steps"]
        require(
            isinstance(steps, list)
            and 1 <= len(steps) <= 30
            and all(isinstance(s, dict) for s in steps)
        )
        steps = [dict(s) for s in steps]
        for i, step in enumerate(steps):
            prefix = f"steps[{i}]."
            step["retries"] = retry_input(step, prefix, adjustments)
            if "unitUSD" in step:
                step["unitUSD"] = amount_input(
                    step["unitUSD"], prefix + "unitUSD", adjustments
                )
        if refresh:
            feed = {
                k + "s": fetch_rates(k)
                for k in ("model", "tool")
                if any(k in s for s in steps)
            }
        if now is None:
            now = time.time_ns() // 1000000
        normal = maximum = 0
        results = []
        for i, s in enumerate(steps, 1):
            name = s.get("name", f"Step {i}")
            require(
                isinstance(name, str)
                and name.strip()
                and len(name.encode("utf-16-le")) <= 128
            )
            fields = set(s) - {"calls", "retries", "name"}
            if fields == {"unitUSD"}:
                cost, info = dollars(s["unitUSD"]), {}
            else:
                fields.discard("snapshot")
                require(fields in ({"tool", "units"}, {"model", "input", "output"}))
                cost, info = quote(
                    s, "tool" if "tool" in fields else "model", feed, now
                )
            base = cost * jobs * count(s["calls"])
            high = base * attempts * (1 + count(s["retries"], 0, 100))
            normal += base
            maximum += high
            results.append(
                dict(
                    info,
                    name=name,
                    normalUSD=usd(base),
                    maximumUSD=usd(high),
                    extraUSD=usd(high - base),
                )
            )
        return {
            "decision": "block" if maximum > limit else "pass",
            "normalUSD": usd(normal),
            "maximumUSD": usd(maximum),
            "extraUSD": usd(maximum - normal),
            "overUSD": usd(max(0, maximum - limit)),
            "affordableJobs": str(limit * jobs // maximum) if maximum else None,
            "steps": results,
            **({"adjustments": adjustments} if adjustments else {}),
        }
    except ValueError as e:
        return {
            "decision": "unknown",
            "reason": str(e) if type(e) is ValueError else "Invalid data",
        }
    except (
        KeyError,
        TypeError,
        AttributeError,
        OSError,
        OverflowError,
        RecursionError,
    ):
        return {
            "decision": "unknown",
            "reason": "Check workflow and pricing availability",
        }


# A fixed example workload per task. Stored locally so the inputs never leave
# this process. Only public model and tool price catalogs are downloaded.
_TASKS = {
    "web_research": {
        "unit": "research question",
        "description": "Two search requests and one summary of snippets. Excludes page downloads and full-text extraction.",
        "steps": [
            {
                "tool": "tool:litescrape:google-search:requests",
                "units": 1,
                "calls": 2,
                "retries": 0,
            },
            {
                "model": "model:gpt-5.5",
                "input": 800,
                "output": 200,
                "calls": 1,
                "retries": 0,
            },
        ],
    },
    "web_search": {
        "unit": "search request",
        "description": "One search request. Excludes reading results or model calls.",
        "steps": [
            {
                "tool": "tool:litescrape:google-search:requests",
                "units": 1,
                "calls": 1,
                "retries": 0,
            }
        ],
    },
    "summarize_text": {
        "unit": "document",
        "description": "One text summary. Excludes retrieval and document parsing.",
        "steps": [
            {
                "model": "model:gpt-5.5",
                "input": 2000,
                "output": 250,
                "calls": 1,
                "retries": 0,
            }
        ],
    },
    "classify_text": {
        "unit": "record",
        "description": "One short text classification per record.",
        "steps": [
            {
                "model": "model:gpt-5.5",
                "input": 300,
                "output": 20,
                "calls": 1,
                "retries": 0,
            }
        ],
    },
    "extract_pdf": {
        "unit": "page",
        "description": "One billed extraction per PDF page. Count pages across all files.",
        "steps": [
            {
                "tool": "tool:unsiloed:extract:pages",
                "units": 1,
                "calls": 1,
                "retries": 0,
            }
        ],
    },
    "website_contacts": {
        "unit": "lookup",
        "description": "One website contact lookup per site. Results are not guaranteed.",
        "steps": [
            {
                "tool": "tool:openwebninja:website-contacts-scraper:requests",
                "units": 1,
                "calls": 1,
                "retries": 0,
            }
        ],
    },
    "address_lookup": {
        "unit": "address",
        "description": "One basic address lookup per address.",
        "steps": [
            {
                "tool": "tool:addressverify:address-lookup-basic:requests",
                "units": 1,
                "calls": 1,
                "retries": 0,
            }
        ],
    },
}


def estimate_task_cost(task, quantity, budget, *, feed=None, now=None, **options):
    """Estimate a task with public rates or an explicitly supplied catalog."""
    try:
        require(isinstance(task, str) and task in _TASKS, "Choose a supported task ID")
        require(
            set(options) <= {"retries", "model", "input", "output"},
            "Unsupported task options",
        )
        template = deepcopy(_TASKS[task])
        steps = template["steps"]
        model = next((s for s in steps if "model" in s), None)
        for key in ("model", "input", "output"):
            if key not in options:
                continue
            require(model is not None, "No model step for this task")
            if key == "model":
                require(
                    isinstance(options[key], str)
                    and re.fullmatch(r"model:[a-z0-9][a-z0-9.-]{1,75}", options[key]),
                    "Choose a public model ID",
                )
            else:
                count(options[key])
            model[key] = options[key]
        adjustments = []
        plan = {
            "jobs": count(quantity),
            "budgetUSD": amount_input(budget, "budget", adjustments),
            "retries": retry_input(options, "", adjustments),
            "steps": steps,
        }
        result = check_workflow(plan, feed=feed, refresh=feed is None, now=now)
        result.update(
            task=task,
            unit=template["unit"],
            scenarioOnly=True,
            plan=plan,
            assumptions=template["description"]
            + " Review plan counts. Each job retry repeats every step. Excludes purchase minimums, taxes, discounts and other fees.",
            next="Verify rates and recheck the actual plan before running. Stop on block or unknown.",
        )
        if adjustments:
            result["adjustments"] = adjustments
        if result["decision"] != "unknown":
            whole, _, fraction = result["normalUSD"].partition(".")
            total = int(whole) * SCALE + int(fraction.ljust(15, "0"))
            result.update(perJobUSD=usd(total // quantity), oneRetryUSD=usd(total * 2))
        return result
    except (TypeError, ValueError, OverflowError, InvalidOperation):
        return {
            "decision": "unknown",
            "reason": "Check task, quantity, budget and overrides.",
        }


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "Duplicate JSON keys")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", default="-")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument(
        "--estimate-task-cost",
        action="store_true",
        help="Estimate a task JSON request with live public rates",
    )
    parser.add_argument("--action", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        if args.action:
            root = Path(os.environ["GITHUB_WORKSPACE"]).resolve()
            path = (root / os.environ["PLAN_FILE"]).resolve()
            require(
                root in path.parents
                and path.is_file()
                and path.stat().st_size <= 1048576
            )
            require(os.environ["REFRESH"] in ("true", "false"))
            args.refresh = os.environ["REFRESH"] == "true"
            raw = path.read_bytes()
        else:
            raw = (
                sys.stdin.buffer.read()
                if args.file == "-"
                else Path(args.file).read_bytes()
            )
        request = json.loads(
            raw,
            object_pairs_hook=unique,
            parse_float=exact_float,
            parse_constant=exact_float,
        )
        if args.estimate_task_cost:
            require(
                not args.action
                and isinstance(request, dict)
                and set(request)
                <= {"task", "quantity", "budget", "model", "input", "output", "retries"}
            )
            require({"task", "quantity", "budget"} <= set(request))
            result = estimate_task_cost(**request)
        else:
            result = check_workflow(request, refresh=args.refresh)
    except (ValueError, KeyError, OSError, RuntimeError):
        result = {"decision": "unknown", "reason": "Invalid workflow file or options"}
    if args.action:
        result = {
            k: v
            for k, v in result.items()
            if k not in ("steps", "reason", "adjustments")
        }
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as f:
            for k, v in result.items():
                print(k, "=", v if v is not None else "", sep="", file=f)
    print(json.dumps(result, indent=2))
    return {"pass": 0, "block": 1, "unknown": 2}[result["decision"]]


if __name__ == "__main__":
    sys.exit(main())
