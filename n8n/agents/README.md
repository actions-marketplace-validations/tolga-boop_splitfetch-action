# Five daily research and cost workflows for n8n

Start with the **competitor release brief**. Enter two public repositories and get a daily list of new releases, flagged changes, evidence and links. The core workflow needs no API key. Optional AI analysis requires a paid provider account.

## Import one workflow

In the n8n editor choose **Import from URL** and paste a raw JSON link below, or download the file and use **Import from File**. All five arrive inactive.

| Workflow | Example inputs | Report |
|---|---|---|
| [Competitor release brief](https://raw.githubusercontent.com/tolga-boop/splitfetch-action/agents-v1.0.0/n8n/agents/competitor.json) | n8n and Activepieces | Release links, review priorities, keyword evidence, optional AI brief |
| [Developer market research](https://raw.githubusercontent.com/tolga-boop/splitfetch-action/agents-v1.0.0/n8n/agents/market.json) | axios, got, ky | Weekly npm download counts, relative share and movement |
| [Website and price monitor](https://raw.githubusercontent.com/tolga-boop/splitfetch-action/agents-v1.0.0/n8n/agents/website.json) | SplitFetch pricing page | Text changes and added or removed dollar amounts |
| [Local restaurant research](https://raw.githubusercontent.com/tolga-boop/splitfetch-action/agents-v1.0.0/n8n/agents/local.json) | NYC ZIP 10001 | Unique establishments, addresses, cuisine and most recent inspection in the sample |
| [AI receptionist forecast](https://raw.githubusercontent.com/tolga-boop/splitfetch-action/agents-v1.0.0/n8n/agents/receptionist.json) | 100 answered calls in 10 days | Projected monthly minutes, cost, headroom and an 85% warning |

1. Run manually with the supplied values. Inspect **Build the report** or **Explain the stop**. For a block test, set the cap to 0.00 and lookupUSD to 0.01. No source lookup should run.
2. Edit **Set your inputs**. Use positive integer volumes and plain decimal USD strings. For the first four workflows, lookupUSD is your incremental cost for one public request. It defaults to zero. Include any real gateway costs you pay. SplitFetch checks estimated usage before fetching sources. It cannot enforce your provider's actual bill.
3. Leave sampleMode on for tests. For real inputs, switch it off. The original example targets stay in test reporting even if you turn it off. Keep installationId blank for anonymous runs. To link checks voluntarily, use a fresh random UUID v4 for that installation. Never put customer IDs or credentials in this field.
4. Check the timezone and publish to run at 8 AM America/New_York. The first successful scheduled execution sets a baseline. Manual runs preview the report without committing state. Changes appear on later scheduled runs. Keep execution history enabled to read results in n8n. To receive notifications, connect your own destination to the final branches. No email or chat delivery is configured.
5. For recurring receptionist forecasts, refresh the aggregate fields each month or map them from your own trusted reporting node before **Plan the batch**. The sample values are static.

## Competitor intelligence

Set **watch** to one to eight public GitHub repositories, such as `vercel/next.js, vitejs/vite`. The workflow checks up to 20 recent releases per repository and ignores drafts, prereleases and moving tags named stable or latest. It shows one release per project on the first run. Subsequent runs compare release IDs. If no IDs overlap, review the history manually. Changes to an existing release ID are outside this check.

Pricing, compatibility, AI and connector labels come from keywords. Use the evidence and release links to confirm what changed. A keyword hit can be incidental. A repository without public GitHub releases may yield no signals.

**Optional AI brief.** First configure n8n Header Auth in **Optional OpenRouter brief** using the Authorization header and your own bearer credential in the n8n credential store. Never paste a key into the workflow. Then set useAI to true. This enables a paid external call even during tests. SplitFetch estimates up to one GPT-4.1 mini call per project at 4,096 input and 250 output tokens, plus the lookup cost. Only projects with signals reach the provider. Each call uses at most 800 characters of structured public evidence from up to three releases. Input tokens are an estimate. The final report retains the original source links. Treat all source text and model responses as untrusted and verify them before acting.

## Scope and limits

- **Developer demand** compares up to eight unscoped public npm names. Consecutive seven-day windows overlap. Automated downloads count. This is a proxy for interest, not revenue or market share.
- **Website** checks up to eight small static HTML pages you are authorized to access. Use canonical HTTPS URLs without queries or redirects. Dynamic content can create noise. The hash is for change detection only. Up to 100 distinct dollar amounts are compared. The workflow checks the size after downloading. Use trusted operator inputs only, enable SSRF protection and restrict outbound access to approved public hosts. Never attach unrestricted user input to the URL list.
- **Local** uses [NYC Open Data restaurant inspections](https://data.cityofnewyork.us/d/43nn-pn8j). It groups up to 500 rows by establishment ID. New to the sample does not mean newly opened. Confirm locations independently. No outreach runs.
- **Receptionist** projects calls at the current daily pace, rounding calls up. Multiply by whole average billed minutes per call and a blended USD rate. The sample projects 300 calls, 1,200 minutes and $120 against $150. Fixed fees, taxes and seasonal shifts are excluded. It never connects to a phone line.

## Data and costs

Each run sends numeric estimates, the cap and any public model ID to the [SplitFetch workflow checker](https://splitfetch.com/workflow-cost-checker). Installation tracking is optional. SplitFetch is operated by the authors. The workflow keeps watchlists, page contents and call records out of the cost request. Public sources receive their respective requests. No payment is collected by these templates. Network errors stop the run. A budget block is a valid decision. A successful cost check does not guarantee a source is available.

Tested using n8n 2.39.8 and manual CLI executions. Local regression tests cover baseline changes and simulated AI output. Live paid AI and scheduled delivery are outside that test. See [n8n workflow static data](https://docs.n8n.io/code/cookbook/builtin/get-workflow-static-data/) for persistence limits.
