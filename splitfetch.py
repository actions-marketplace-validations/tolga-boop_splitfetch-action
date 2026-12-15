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


# Reviewed public operation metadata. Price, minimum and freshness always come from
# the caller's feed or the existing allowlisted tool-rates catalog.
_SELLERS = {
    "forecast": {
        "label": "Weather forecast",
        "guidance": "Supply point as latitude,longitude. Select the requested event time "
        "from the returned forecast. If it falls outside the forecast horizon, "
        "stop.",
        "inputs": ["point", "eventTime"],
        "outputs": ["forecast", "rain_forecast"],
        "offers": [
            {
                "tool": "tool:myradar:forecast:requests",
                "operation": "GET /v1/forecast/{point}",
                "parameters": {"path.point": "{point}"},
            }
        ],
    },
    "weather_alerts": {
        "label": "Weather alerts",
        "guidance": "Check active warning polygons at a US point.",
        "inputs": ["latitude", "longitude"],
        "outputs": ["warnings"],
        "offers": [
            {
                "tool": "tool:myradar:severe:requests",
                "operation": "GET /v1/severe/warnings/{lat}/{lon}",
                "parameters": {"path.lat": "{latitude}", "path.lon": "{longitude}"},
            }
        ],
    },
    "local_search": {
        "label": "Find local businesses",
        "guidance": "One search can return several places. Select and verify the correct "
        "listing. Availability and extra result pages are excluded.",
        "inputs": ["location", "category"],
        "outputs": ["places", "place", "placeId", "results_found"],
        "offers": [
            {
                "tool": "tool:litescrape:google-maps:requests",
                "operation": "GET /api/google/maps",
                "parameters": {"query.q": "{category} in {location}"},
            },
            {
                "tool": "tool:openwebninja:local-business-data:requests",
                "operation": "GET /local-business-data/search",
                "parameters": {"query.query": "{category} in {location}"},
            },
        ],
    },
    "place_reviews": {
        "label": "Read place reviews",
        "guidance": "Use the verified Google place ID for one selected listing. "
        "Increase calls to cover more listings.",
        "inputs": ["placeId"],
        "outputs": ["reviews"],
        "offers": [
            {
                "tool": "tool:litescrape:google-reviews:requests",
                "operation": "GET /api/google/reviews",
                "parameters": {"query.place_id": "{placeId}"},
            }
        ],
    },
    "directions": {
        "label": "Driving directions",
        "guidance": "Use a confirmed destination. One request per route.",
        "inputs": ["origin", "destination"],
        "outputs": ["route"],
        "offers": [
            {
                "tool": "tool:openwebninja:driving-directions:requests",
                "operation": "GET /driving-directions/get-directions",
                "parameters": {
                    "query.origin": "{origin}",
                    "query.destination": "{destination}",
                },
            }
        ],
    },
    "charging_stations": {
        "label": "Find EV chargers",
        "guidance": "Search for charging stations near a location. Confirm the "
        "selected station before routing.",
        "inputs": ["location"],
        "outputs": ["stations", "place", "results_found"],
        "offers": [
            {
                "tool": "tool:openwebninja:ev-charge-finder:requests",
                "operation": "GET /ev-charge-finder/search-by-location",
                "parameters": {"query.near": "{location}"},
            }
        ],
    },
    "extract_pdf": {
        "label": "Extract PDF fields",
        "guidance": "Count billed pages per document in units. Request the address field "
        "if needed. Wait for a successful extraction and verify confidence.",
        "inputs": ["document", "fieldSchema"],
        "outputs": ["fields", "address"],
        "offers": [
            {
                "tool": "tool:unsiloed:extract:pages",
                "operation": "POST /v2/extract",
                "parameters": {
                    "body.file_url": "{document}",
                    "body.schema_data": "{fieldSchema}",
                },
            }
        ],
    },
    "parse_document": {
        "label": "Parse a document",
        "guidance": "Count pages per document in units. Use the standard page meter.",
        "inputs": ["document"],
        "outputs": ["text"],
        "offers": [
            {
                "tool": "tool:unsiloed:parse:pages",
                "operation": "POST /parse",
                "parameters": {"body.file": "{document}"},
            }
        ],
    },
    "classify_document": {
        "label": "Classify documents",
        "guidance": "Provide classes and the page count per document.",
        "inputs": ["document", "categories"],
        "outputs": ["category"],
        "offers": [
            {
                "tool": "tool:unsiloed:classify:pages",
                "operation": "POST /classify",
                "parameters": {
                    "body.file_url": "{document}",
                    "body.categories": "{categories}",
                },
            }
        ],
    },
    "verify_address": {
        "label": "Verify US residential addresses",
        "guidance": "One basic lookup per US residential address. Check the address "
        "before passing it to another seller.",
        "inputs": ["address"],
        "outputs": ["address_valid", "verifiedAddress"],
        "offers": [
            {
                "tool": "tool:addressverify:address-lookup-basic:requests",
                "operation": "POST /service/lookup/address",
                "parameters": {"body.address": "{address}"},
            }
        ],
    },
    "web_search": {
        "label": "Search the web",
        "guidance": "One standard results request per query. Reading linked pages is "
        "separate.",
        "inputs": ["query"],
        "outputs": ["results", "results_found"],
        "offers": [
            {
                "tool": "tool:litescrape:google-search:requests",
                "operation": "GET /api/google/search",
                "parameters": {"query.q": "{query}"},
            },
            {
                "tool": "tool:openwebninja:realtime-web-search:requests",
                "operation": "GET /realtime-web-search/search",
                "parameters": {"query.q": "{query}"},
            },
        ],
    },
    "news_search": {
        "label": "Search news",
        "guidance": "One result page per request. Check publication dates and original "
        "sources.",
        "inputs": ["query"],
        "outputs": ["articles", "results_found"],
        "offers": [
            {
                "tool": "tool:openwebninja:real-time-news-search:requests",
                "operation": "GET /real-time-news-search/search",
                "parameters": {"query.query": "{query}"},
            }
        ],
    },
    "job_search": {
        "label": "Find job openings",
        "guidance": "Check listings and dates. This only covers a search.",
        "inputs": ["role", "location"],
        "outputs": ["jobs", "results_found"],
        "offers": [
            {
                "tool": "tool:openwebninja:jsearch:requests",
                "operation": "GET /jsearch/search-v2",
                "parameters": {"query.query": "{role} in {location}"},
            }
        ],
    },
    "shopping_search": {
        "label": "Compare product listings",
        "guidance": "Search listings. Verify price and availability separately before "
        "ordering.",
        "inputs": ["product"],
        "outputs": ["products", "results_found"],
        "offers": [
            {
                "tool": "tool:litescrape:google-shopping:requests",
                "operation": "GET /api/google/shopping",
                "parameters": {"query.q": "{product}"},
            },
            {
                "tool": "tool:openwebninja:realtime-product-search:requests",
                "operation": "GET /realtime-product-search/search",
                "parameters": {"query.q": "{product}"},
            },
        ],
    },
    "generate_image": {
        "label": "Generate an image",
        "guidance": "Enter credits per image from a separate seller estimate. Never "
        "assume one credit per generation.",
        "inputs": ["imagePrompt", "settings"],
        "outputs": ["image"],
        "offers": [
            {
                "tool": "tool:vimmerse:image:credits",
                "operation": "POST /v2/image/text-2-image",
                "parameters": {
                    "body.prompt": "{imagePrompt}",
                    "body.option": "{settings}",
                },
            }
        ],
    },
}

_PHRASES = [
    [
        "forecast",
        "\\b(?:forecast(?:s)?|weather(?! alerts?| warnings?)|rain(?:s|y|ing|fall)?|precipitation|myradar)\\b",
    ],
    [
        "weather_alerts",
        "\\b(?:weather (?:alerts?|warnings?)|storm warnings?|severe alerts?)\\b",
    ],
    [
        "extract_pdf",
        "\\b(?:extract(?:ing|ion)?|read|pull|capture)\\b.{0,76}\\b(?:pdfs?|documents?|invoices?|orders?|fields?|addresses|address|receipts?)\\b|\\b(?:pdfs?|invoices?|work orders?)\\b.{0,35}\\b(?:extract|addresses|address|fields)\\b",
    ],
    [
        "classify_document",
        "\\b(?:classify|categorize|classifying|categorise)\\b.{0,35}\\b(?:pdfs?|documents?|invoices?)\\b",
    ],
    [
        "parse_document",
        "\\b(?:parse|convert|ocr)\\b.{0,28}\\b(?:pdfs?|documents?|scans?)\\b|\\bpdf to (?:text|markdown)\\b",
    ],
    [
        "verify_address",
        "\\b(?:verify|validate|check|verification|validation)\\b.{0,48}\\b(?:addresses|address)\\b|\\b(?:address|addresses)\\b.{0,35}\\b(?:verification|validation|validate|verify|check)\\b|\\baddressverify\\b",
    ],
    [
        "charging_stations",
        "\\b(?:ev (?:chargers?|charging)|charging (?:stations?|points?))\\b",
    ],
    [
        "local_search",
        "\\b(?:local (?:business(?:es)?|companies|vendors?|providers?|suppliers?)|places? near(?:by)?|google maps|business listings?|tent (?:rentals?|companies|providers?|suppliers?)|rental (?:companies|shops?)|restaurants?|plumbers?|electricians?|coffee shops?|cafes?|caterers?|florists?|hotels?|pharmacies|pharmacy|venues?|nearby (?:shops?|businesses|vendors?|stores?))\\b",
    ],
    [
        "place_reviews",
        "\\b(?:google|customer|place|business|restaurant|read|fetch|check|get|their|see) (?:the |their )?reviews?\\b",
    ],
    [
        "directions",
        "\\b(?:directions|driving (?:route|distance|time)|drive time|route to)\\b",
    ],
    ["news_search", "\\b(?:news|headlines)\\b"],
    [
        "job_search",
        "\\b(?:job (?:postings?|listings?|openings?|search)|open jobs|vacancies)\\b",
    ],
    [
        "shopping_search",
        "\\b(?:shopping|product (?:search|prices?|listings?)|compare prices?|shop for)\\b",
    ],
    [
        "web_search",
        "\\b(?:web search|search (?:the )?(?:web|internet|online)|search results|google search|look up online)\\b",
    ],
    [
        "generate_image",
        "\\b(?:create|generate|draw|make) (?:an? |some )?(?:image|picture|illustration)s?\\b|\\bimage generation\\b",
    ],
]

_SIGNALS = {
    "rain_forecast": "Use the forecast for the requested location and event time. Continue only if it "
    "indicates rain under the buyer’s chosen rule.",
    "address_valid": "Continue only when the previous lookup confirms a valid US residential address.",
    "results_found": "Continue only if the previous search returned usable results.",
}

_UNSUPPORTED = (
    "\\b(?:send|email|sms|text me|call|book|reserve|order now|pay|purchase|buy|charge "
    "my|schedule|hire|cancel|delete|transfer|summari[sz]e|translate|publish|post "
    "to|notify|contact|fix|repair my|execute|apply for|write|dispatch|sign "
    "up|subscribe|otherwise|unless|except|without|ignore|do not|don't|never|instead|else|not|no "
    "rain|doesn't|isn't)\\b"
)


def _infer_steps(text):
    require(
        isinstance(text, str)
        and text.strip()
        and len(text.encode("utf-16-le")) <= 1000
        and not re.search(
            r"[\x00-\x1f\x7f@]|https?:|www\.|[0-9]{7}|bearer\s|(?:api.?key|password|secret|token)\s*[:=]|(?:sk|sf|odl)[_-][a-z0-9_-]{8}",
            text,
            re.IGNORECASE,
        ),
        "Use a short public task description without URLs or private inputs.",
    )
    words = " ".join(re.sub(r"[-–—]", " ", text.lower().replace("’", "'")).split())
    if re.search(_UNSUPPORTED, words, re.ASCII):
        return []
    conditions = re.findall(
        r"\b(?:if|when|provided|depending|in case)\b", words, re.ASCII
    )
    if conditions:
        positive = re.search(
            r"\b(?:if|when|in case of)\b[^,.;!?]{0,42}\b(?:rain|rains|rainy|raining|precipitation)\b",
            words,
        )
        prior = re.search(
            r"\b(?:rain|rains|rainy|raining)\b[^.?!]*[.?!]\s*if so\b", words
        )
        if (
            len(conditions) != 1
            or not (positive or prior)
            or re.search(
                r"\b(?:snow|dry|sunny|clear|unlikely|stops?|ends?|over|above|below|less than|under|or|zero|low|won't|cannot|can't|fails?)\b|%",
                words,
            )
        ):
            return []
    found = {}
    for clause in re.split(
        r"[.;!?]+|\b(?:then|and|also|next)\b", words, flags=re.ASCII
    ):
        matches = [
            cap for cap, pattern in _PHRASES if re.search(pattern, clause, re.ASCII)
        ]
        if (
            not matches
            and clause.strip()
            and not re.fullmatch(r"(?:if|when) (?:so|yes|needed),?", clause.strip())
        ):
            return []
        for cap in matches:
            found[cap] = None
    if len(found) > 8:
        return []
    if conditions:
        if len(found) != 2 or "forecast" not in found:
            return []
        del found["forecast"]
        return [
            {"capability": "forecast"},
            {"capability": next(iter(found)), "when": "rain_forecast"},
        ]
    return [{"capability": cap} for cap in found]


def _seller_request(request, assembly):
    if isinstance(request, str):
        request = {"goal": request}
    keys = {"goal", "steps"}
    if assembly:
        keys.update(("jobs", "budgetUSD", "retries"))
    require(
        isinstance(request, dict) and set(request) <= keys,
        "Unsupported seller request fields",
    )
    require(
        not ("goal" in request and "steps" in request), "Choose either goal or steps"
    )
    clean = {}
    if assembly:
        clean["jobs"] = count(request.get("jobs", 1))
        clean["retries"] = count(request.get("retries", 0), 0, 100)
        if "budgetUSD" in request:
            clean["budgetUSD"] = amount_input(request["budgetUSD"], "budgetUSD", [])
    if "goal" in request:
        clean["steps"] = _infer_steps(request["goal"])
    elif "steps" in request:
        steps = request["steps"]
        require(isinstance(steps, list) and 1 <= len(steps) <= 8, "Use 1–8 steps")
        for i, step in enumerate(steps):
            require(
                isinstance(step, dict)
                and set(step)
                <= {"capability", "calls", "tool", "units", "retries", "when"}
            )
            cap = step.get("capability")
            require(
                isinstance(cap, str) and cap in _SELLERS, "Use a supported capability"
            )
            if "tool" in step:
                require(
                    any(o["tool"] == step["tool"] for o in _SELLERS[cap]["offers"]),
                    "Choose a listed tool for this capability",
                )
            for name in ("calls", "units"):
                if name in step:
                    count(step[name])
            count(step.get("retries", 0), 0, 100)
            if "when" in step:
                signal = step["when"]
                require(
                    0 < i == len(steps) - 1
                    and isinstance(signal, str)
                    and signal in _SIGNALS
                    and signal in _SELLERS[steps[i - 1]["capability"]]["outputs"],
                    "Only the final step can depend on a signal from the preceding step",
                )
        clean["steps"] = deepcopy(steps)
    else:
        require(not assembly, "Provide a goal or ordered steps")
    return clean


def _seller_match(step, feed, now):
    cap = step["capability"]
    spec = deepcopy(_SELLERS[cap])
    candidates = []
    unavailable = []
    for offer in spec.pop("offers"):
        tool = offer["tool"]
        if "tool" in step and step["tool"] != tool:
            continue
        try:
            price, info = quote({"tool": tool, "units": 1}, "tool", feed, now)
            require(price > 0)
            source = info["source"]
            domain = source.removesuffix("/manifest.json")
            candidates.append(
                (
                    price,
                    dict(
                        offer,
                        seller=info["provider"],
                        unit=info["unit"],
                        perUnitUSD=info["perUnitUSD"],
                        minimumUSD=info["minimumUSD"],
                        plan=info["plan"],
                        checked=info["checked"],
                        source=source,
                        guide=domain + "/llms.txt",
                        openapi=domain
                        + "/services/"
                        + tool.split(":")[2]
                        + "/openapi.json",
                    ),
                )
            )
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            unavailable.append(tool)
    candidates.sort(key=lambda pair: pair[0])
    return dict(
        spec,
        capability=cap,
        candidates=[row for _, row in candidates],
        unavailable=unavailable,
    )


def _seller_scenario(path, steps, fields, feed, now):
    plan = {
        "jobs": fields["jobs"],
        "retries": fields["retries"],
        "steps": [
            {k: s[k] for k in ("tool", "calls", "units", "retries")} for s in steps
        ],
    }
    if "budgetUSD" in fields:
        plan["budgetUSD"] = fields["budgetUSD"]
    checked = check_workflow({"budgetUSD": "0", **plan}, feed, now=now)
    require(checked["decision"] in ("pass", "block"), "Cannot verify the usage cost")
    result = {k: checked[k] for k in ("normalUSD", "maximumUSD", "extraUSD")}
    result.update(path=path, plan=plan, decision="unbudgeted")
    if "budgetUSD" in fields:
        result.update(
            {k: checked[k] for k in ("decision", "overUSD", "affordableJobs")}
        )
    return result


def _plan_sellers(request, feed, now, assembly):
    fields = _seller_request(request, assembly)
    requested = fields.get("steps")
    if requested == []:
        no_match = {
            "reason": "No complete match. Choose supported capabilities explicitly.",
            "capabilities": list(_SELLERS),
            "executed": False,
        }
        if assembly:
            return dict(no_match, decision="unknown")
        return dict(no_match, status="unmatched", matches=[])
    if feed is None:
        feed = {"tools": fetch_rates("tool")}
    if now is None:
        now = time.time_ns() // 1000000
    steps = requested or [{"capability": cap} for cap in _SELLERS]
    matches = [_seller_match(s, feed, now) for s in steps]
    complete = all(m["candidates"] for m in matches)
    if not assembly:
        reply = {
            "status": "catalog"
            if requested is None
            else "matched"
            if complete
            else "unavailable",
            "matches": matches,
            "executed": False,
            "ranking": "Fresh supported offers by listed usage rate per unit. Review funding minimums and seller suitability separately.",
        }
        if requested is not None:
            reply["steps"] = requested
        return reply
    nodes = []
    for i, (step, match) in enumerate(zip(steps, matches)):
        if not match["candidates"]:
            return {
                "decision": "unknown",
                "executed": False,
                "reason": "Missing, stale or ambiguous price for " + step["capability"],
                "matches": matches,
            }
        chosen = match["candidates"][0]
        if chosen["unit"] == "credit" and "units" not in step:
            return {
                "decision": "unknown",
                "executed": False,
                "reason": "Supply the seller's estimated credits per call",
                "matches": matches,
            }
        when = None
        if "when" in step:
            signal = step["when"]
            when = {
                "step": i,
                "signal": signal,
                "test": _SIGNALS[signal],
                "ifUnknown": "stop",
            }
        bindings = {}
        for key in match["inputs"]:
            source = "place" if key == "destination" else key
            bindings[key] = next(
                (
                    f"step{n['step']}.{source}"
                    for n in reversed(nodes)
                    if source in n["outputs"]
                ),
                "input." + key,
            )
        selection = (
            "Requested tool"
            if "tool" in step
            else "Only available match"
            if len(match["candidates"]) == 1
            else "Lowest listed usage price per unit among supported matches"
        )
        nodes.append(
            dict(
                chosen,
                step=i + 1,
                capability=step["capability"],
                label=match["label"],
                inputs=bindings,
                outputs=match["outputs"],
                when=when,
                calls=step.get("calls", 1),
                units=step.get("units", 1),
                retries=step.get("retries", 0),
                guidance=match["guidance"],
                selection=selection,
                alternatives=match["candidates"][1:],
                unavailable=match["unavailable"],
            )
        )
    scenarios = []
    condition = nodes[-1]["when"]
    if condition:
        scenarios.append(
            _seller_scenario("condition_false", nodes[:-1], fields, feed, now)
        )
    scenarios.append(
        _seller_scenario(
            "condition_true" if condition else "all", nodes, fields, feed, now
        )
    )
    full = {k: v for k, v in scenarios[-1].items() if k != "path"}
    return dict(
        full,
        steps=nodes,
        scenarios=scenarios,
        executed=False,
        assumptions="One call and one billable unit per step unless specified. Funding minimums, taxes and fees are separate.",
        next="Verify the input and output mappings. Evaluate any condition yourself and stop if uncertain. Set a cap and recheck the selected plan before approval. No actions or payments.",
    )


def _seller_result(request, feed, now, assembly):
    try:
        return _plan_sellers(request, feed, now, assembly)
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OSError,
        OverflowError,
        RecursionError,
        InvalidOperation,
    ):
        problem = {
            "reason": "Invalid seller request or unavailable price catalog.",
            "executed": False,
        }
        return (
            dict(problem, decision="unknown")
            if assembly
            else dict(problem, status="unavailable", matches=[])
        )


def discover_sellers(request=None, feed=None, *, now=None):
    """Match a goal or structured steps locally. Omit request to list all supported sellers."""
    return _seller_result({} if request is None else request, feed, now, False)


def assemble_workflow(request, feed=None, *, now=None):
    """Build a conditional usage estimate. The caller resolves inputs and evaluates signals."""
    return _seller_result(request, feed, now, True)


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "Duplicate JSON keys")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", default="-")
    parser.add_argument("--refresh", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--discover-sellers",
        action="store_true",
        help="Match a goal or list public API offers. Reads public prices.",
    )
    modes.add_argument(
        "--assemble-workflow",
        action="store_true",
        help="Assemble a priced plan without executing it. Reads public prices.",
    )
    modes.add_argument(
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
        if args.action:
            mode = os.environ.get("SELLER_MODE", "check")
            require(mode in ("check", "discover", "assemble"), "Unknown mode")
            require(
                mode == "check" or args.refresh,
                "Seller planning requires refresh enabled",
            )
            args.discover_sellers = mode == "discover"
            args.assemble_workflow = mode == "assemble"
        if args.discover_sellers:
            require(isinstance(request, dict))
            result = discover_sellers(request)
        elif args.assemble_workflow:
            require(isinstance(request, dict))
            if args.action:
                require("budgetUSD" in request)
            result = assemble_workflow(request)
        elif args.estimate_task_cost:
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
    except (ValueError, KeyError, OSError, RuntimeError, TypeError, OverflowError):
        result = {"decision": "unknown", "reason": "Invalid workflow file or options"}
    if args.action:
        # CI logs and outputs contain only our fixed statuses, known seller IDs and numeric bounds.
        fields = {
            "decision",
            "status",
            "normalUSD",
            "maximumUSD",
            "extraUSD",
            "overUSD",
            "affordableJobs",
        }
        public = {k: v for k, v in result.items() if k in fields}
        if args.discover_sellers:
            public["sellerTools"] = json.dumps(
                [
                    offer["tool"]
                    for match in result.get("matches", [])
                    for offer in match["candidates"]
                ],
                separators=(",", ":"),
            )
        if args.assemble_workflow and "scenarios" in result:
            public["sellerTools"] = json.dumps(
                [s["tool"] for s in result["steps"]], separators=(",", ":")
            )
            public["pathCosts"] = json.dumps(
                {s["path"]: s["maximumUSD"] for s in result["scenarios"]},
                separators=(",", ":"),
            )
        result = public
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as f:
            for k, v in result.items():
                print(k, "=", v if v is not None else "", sep="", file=f)
    print(json.dumps(result, indent=2))
    if args.discover_sellers:
        return 0 if result.get("status") in ("catalog", "matched") else 2
    if not args.action and result.get("decision") == "unbudgeted":
        return 0
    return {"pass": 0, "block": 1}.get(result.get("decision"), 2)


if __name__ == "__main__":
    sys.exit(main())
