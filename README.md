# From SQLite to Notion: Building a Private Daily School Watch in an Evening

A personal automation that watches 8 junior high school websites every morning, extracts news + events with Gemini, and pipes them into a Notion workspace I read on my phone. Built with Python, notion-client 3.x, google-genai, and Windows Task Scheduler.

---

I have a private SQLite database of 302 Japanese junior high schools — name, prefecture, official URL, 偏差値, school code, the works. It's been sitting there for over a year, scraped daily by a Python cron job running on a WSL2 box with a local LLM (Nemotron 9B via vLLM).

That box is overkill for what I actually need: **watch 8 schools we're realistically considering for my kid**, get a daily digest on my phone, decide where to spend our open-house Saturdays.

This is the story of porting the relevant slice to Notion as a one-evening project, the surprises along the way, and the code that's now ticking every morning at 7:30.

## Goals

- **Phone-first viewing** — Notion mobile app, not a webapp I'd have to deploy and remember to keep alive.
- **No new server** — leverage what I already pay for (Notion + Gemini free tier). No FastAPI, no Docker, no cloud bill.
- **Zero context-switch for adding schools** — if I want to start watching a 9th school, I tick a checkbox in Notion. Code doesn't change.
- **Idempotent** — re-running the pipeline should never duplicate entries.
- **Family-shareable later** — Notion makes it trivial to invite my partner to the same workspace if we end up wanting that.

## Why not just keep using the local SQLite?

The 302-school SQLite + nightly Nemotron extraction is a great research tool, but:

- It lives on a Linux box I have to SSH into.
- The viewer is a quick Streamlit page — fine on my laptop, hostile on a phone.
- Sharing it with my partner would mean exposing a service through Tailscale or building a real frontend. Cost of "real frontend" > value for 8 schools.

Notion solves all of this for free if I can teach it to ingest data.

## Architecture

```
┌──────────────────┐        ┌───────────────────┐
│ Windows Task     │  cron  │  Python script    │
│ Scheduler (7:30) │ ─────▶ │  daily_update.py  │
└──────────────────┘        └────────┬──────────┘
                                     │
                ┌────────────────────┼─────────────────┐
                ▼                    ▼                 ▼
        ┌──────────────┐   ┌─────────────────┐ ┌────────────────┐
        │ Notion: read │   │ requests: fetch │ │ Gemini 2.5     │
        │ ウォッチ対象  │   │ school HTML     │ │ Flash: extract │
        │ schools      │   │ (8 sites)       │ │ news + events  │
        └──────────────┘   └─────────────────┘ └────────┬───────┘
                                                        │
                                     ┌──────────────────┴───────┐
                                     ▼                          ▼
                            ┌─────────────────┐        ┌──────────────────┐
                            │ Notion お知らせ │        │ Notion 学校      │
                            │ DB (write)      │        │ イベント DB(write)│
                            └─────────────────┘        └──────────────────┘
```

Everything outside Notion runs on a single Windows desktop. No web server is exposed, no cron daemon needs to be alive on a Linux box, no SSH tunnels. Task Scheduler triggers a Python script, the script writes to Notion, my phone shows the result. Done.

## The Notion side

Four databases under one parent page:

| DB | Purpose | Source |
|---|---|---|
| **学校** (Schools) | 8 watched schools + their official URLs + a `ウォッチ対象` checkbox | Seeded once from SQLite |
| **お知らせ** (News) | Daily-fed announcements from each school's site | Auto-written by cron |
| **学校イベント** (Events) | Future-dated events with type/target/registration metadata | Auto-written by cron |
| **学校** has `relation` to both child DBs | So tapping a school shows just its news/events | — |

The mobile layout is what justified all of this: the top page shows a List-view of recent news, a clickable list of the 8 schools, an inline event list, and at the bottom a management section with the actual DB pages. One vertical scroll, zero horizontal scroll — Notion mobile renders List views well, Tables badly.

## The pipeline code

The whole thing is four small files in `C:\jr-high-db-notion\`:

```
.
├── .env                  # NOTION_TOKEN + GEMINI_API_KEY
├── pyproject.toml        # uv-managed deps
├── cleaners.py           # title cleaning, junk filters, category heuristics
├── gemini_extractor.py   # Gemini API wrapper
├── notion_adapter.py     # Notion API wrapper
└── daily_update.py       # pipeline entry point
```

Total: ~400 lines of Python.

### `gemini_extractor.py` — one-shot, two arrays

The Gemini call returns **both news and events from a single prompt** to save API quota. `response_mime_type="application/json"` plus a clear schema gets you parseable JSON every time:

```python
prompt = f"""以下は{school_name}の公式サイトです。掲載情報から JSON オブジェクトを返してください。

{{
  "news": [
    {{"title": "...", "date": "YYYY-MM-DD or null",
      "category": "news|exam|event|club|admission|other",
      "url": "URL or null"}}
  ],
  "events": [
    {{"name": "...", "date": "YYYY-MM-DD or null",
      "type": "文化祭|体育祭|オープンスクール|...",
      "target": "受験生|保護者|...",
      "registration_required": true|false,
      "url": "URL or null"}}
  ]
}}

【news rules】Maximum 10 items. Use only dates explicitly written.
Skip menu items, nav, copyright, external media, titles ≤4 chars.

【events rules】Maximum 10 items. Only **future** dated events.
Past reports ("X was held") go to news, not events.
"""

resp = client.models.generate_content(
    model="gemini-2.5-flash",
    contents=prompt,
    config=types.GenerateContentConfig(
        temperature=0.1,
        response_mime_type="application/json",
    ),
)
```

Two things matter here:

1. **`response_mime_type="application/json"`** — Gemini's structured output mode. Saves you from regex-parsing the response or stripping markdown fences.
2. **Negative examples in the prompt** — "Past reports go to news, not events." Without this rule, every 体育祭の様子 article ends up in the events calendar.

The 8 schools × ~3000 chars HTML × 1 prompt each = ~8 Gemini calls per day. Free tier is 1,000/day. I am not concerned.

### `notion_adapter.py` — and the data sources gotcha

This is where I hit the only real wall of the project. The Notion API got a major reshape in September 2025: databases can now have multiple **data sources**, and many SDK methods got moved.

If you write the obvious code:

```python
client.databases.query(database_id=...)  # ❌ AttributeError
```

…you get `AttributeError: 'DatabasesEndpoint' object has no attribute 'query'` with `notion-client>=3.0`. The new shape uses data source IDs:

```python
client.request(
    path=f"data_sources/{data_source_id}/query",
    method="POST",
    body={"page_size": 100, "filter": filter_obj},
)
```

And `pages.create` now wants `parent={"type": "data_source_id", "data_source_id": "..."}` instead of `parent={"database_id": "..."}`. Easy once you know, lost an hour because the SDK is brand new and Stack Overflow hasn't caught up.

The adapter exposes four functions:

```python
def fetch_watch_targets() -> list[dict]                    # read schools with ウォッチ対象=YES
def existing_titles_for_school(school_page_id) -> set[str] # dedup support
def existing_event_names_for_school(school_page_id) -> set[str]
def insert_update(school_page_id, title, url, category, published_date) -> None
def insert_event(school_page_id, name, event_type, target, date, ...) -> None
```

That's the entire surface between Python and Notion. Adding a 9th school is "tick the checkbox in Notion" — no code change.

### `cleaners.py` — heuristics distilled from 302 schools

This is the part you can't write for 8 schools in a single sitting:

```python
JUNK_TITLES = {
    "ページの上部へ", "クラブ", "メディア掲載", "説明会情報", "出願者数",
    "合格発表サイト", "一般入試", "ecomame", "留学レポート一覧", ...
}

JUNK_PATTERNS = [
    re.compile(r"TBS NEWS DIG|STVニュース|メ〜テレ|日刊スポーツ|THE ANSWER"),
    re.compile(r"〒\d{3}"),                # postal codes
    re.compile(r"TEL.*FAX"),               # contact info
    re.compile(r"Copyright|©"),
    ...
]

CATEGORY_RULES = [
    (re.compile(r"入試|説明会|出願|合格発表"), "exam"),
    (re.compile(r"部[ 　]|部活|大会|選手権"), "club"),
    (re.compile(r"卒業式|入学式|始業式|体育祭|文化祭"), "event"),
    ...
]
```

I built these by looking at ~300 schools' worth of titles and seeing what consistently appeared as noise. For 8 schools you couldn't develop this catalog from scratch — most of these patterns would never appear in your sample. This is the single biggest reason the project shipped in an evening: I imported a battle-tested rule set that I'd already debugged on an order of magnitude more data.

### `daily_update.py` — the pipeline

```python
def main() -> None:
    targets = notion_adapter.fetch_watch_targets()          # 8 schools
    htmls = step_fetch(targets)                             # requests.get each
    per_school = step_extract(htmls, targets)               # one Gemini call per school
    n_news = step_save_news(per_school)                     # dedup → Notion news DB
    n_events = step_save_events(per_school)                 # dedup → Notion events DB
    print(f"完了: お知らせ {n_news}件 / イベント {n_events}件")
```

Each step:

- **fetch**: `requests.get` with a sane User-Agent, 15s timeout, 0.5s sleep between schools, fallback if response is < 3000 chars (most landing pages have more, so a small one means a redirect / soft-404).
- **extract**: per-school Gemini call. Failures are logged and the school is skipped.
- **save_news / save_events**: query existing titles per school, drop dupes by exact title match. The two saves use different DBs but share the same logic.

Total runtime: about 30 seconds for 8 schools. The bottleneck is the per-school 0.5s sleep (politeness) plus Gemini latency (~1s each).

## Gotchas I'd warn the next person about

### 1. `notion-client>=3.0` is a breaking change you can't avoid

If you `pip install notion-client` today you get 3.x and `databases.query` is gone. Either use `data_sources/{id}/query` via `client.request(...)`, or pin to `notion-client<3` if you're maintaining old code. The SDK docs are sparse; the Notion API reference itself is the most reliable source.

### 2. Notion view ordering can't be set via API

You can create views with `type=list|board|calendar|table|gallery`, set their sort/filter/show, and update them in-place. You **cannot** reorder them or set which one is the default. The first-created view is the default; the user can drag the tabs in the UI per-device.

I worked around this by:

- Creating the **mobile-friendly List view as the primary embed** on the top page (since linked views render their own first view).
- Telling myself the source-database default doesn't matter because most of my reading happens from the top page anyway.

### 3. Notion mobile **remembers the selected view per device**

Once you tap `📱 List` once, it sticks. Good news, but it means there's no way for a programmatic setup to give every device the right default — it's first-tap permanence per device.

### 4. Notion API rate limits + dedup cost

A naive implementation queries the news DB once per item to check for duplicates. For each school I instead fetch the **full list of existing titles for that school upfront**, build a Python set, then compare in memory. Same dedup result, 1 API call per school instead of N.

### 5. Linked database views vs source database views

When you embed a database with `<database data-source-url="...">` in Notion markdown, you create a **new linked-database container** with its own URL and its own views. The source DB's existing views (the `📱 List` I built earlier) are not automatically shown there. If you want a specific view as the embed, create it directly on the embedded container — don't expect it to inherit.

### 6. The MCP `/schedule` cul-de-sac

I tried to skip the Python + cron path entirely and run this as a Claude Code remote routine using `/schedule`. The remote agent would use the Notion MCP connector that's available in the claude.ai chat UI.

The result: **Notion is connectable for chat but not yet surfaced to remote routines**. The routine API listed Google Drive / Gmail / Calendar as available connectors, no Notion. I burned 20 minutes confirming this before giving up and falling back to the Python+Task-Scheduler plan. If this changes (and it probably will), this whole project collapses to a single `/schedule` prompt.

## What the cron actually does, day 1

```
[daily-notion] パイプライン開始
[daily-notion] ウォッチ対象 8校: 専修大学松戸中学校, 光英VERITAS中学校, ...
[fetch] 8校をrequestsで取得開始
  [fetch] 光英VERITAS中学校 error: ... getaddrinfo failed
[fetch] 完了: OK:7 FAIL:1
[extract] news 41件 / events 12件 抽出
[news] 新着39件を お知らせDB に投入
[events] 新着12件を 学校イベントDB に投入
[daily-notion] 完了: お知らせ 39件 / イベント 12件
```

(The DNS failure was my fault — I'd typed the wrong URL in Notion. Fixed by updating the school's `公式URL` property; no code change.)

## Cost

- **Gemini 2.5 Flash**: 8 requests/day → 240/month. Free tier: 1,000/day, ~3 orders of magnitude headroom.
- **Notion**: free personal plan.
- **Compute**: my Windows desktop, which is on anyway.

So: $0/month for the lifetime of the project.

## What I'd do differently

- **Persist a per-school last-fetched timestamp** to back off on schools that error several days in a row. Right now a permanently-dead URL is re-tried every day. Forever.
- **Send a Slack/email digest** when a high-priority event drops (entrance exam announcements). Currently I rely on opening the page myself.
- **Run nightly instead of mornings** so the data is fresh when I check at 7:30, instead of `the data is whatever the cron just finished writing as I open the app`. Latency is tiny but it's not zero.
- **Move the news scraping to a tiny serverless thing** (Cloudflare Workers / GitHub Actions) so my desktop doesn't have to be on. Probably the next refactor.

## Was it worth it?

This whole thing took one evening, including the 20 minutes I wasted on `/schedule` and the hour I wasted on the `notion-client 3.x` migration. The result is something my partner and I both look at on our phones every morning — a single calm Notion page with the relevant news and upcoming events from 8 schools.

The "real" version of this is a school comparison SaaS like みんなの中学情報. Theirs is broader and better-edited. Ours is narrower, daily-fresh, owned by us, and shows exactly the 8 schools we care about with no ads.

For a personal, family-scope automation, this hits the sweet spot: enough infrastructure to be useful, little enough to never become a chore.

---

### Stack summary

- **Language**: Python 3.12 (uv-managed)
- **HTTP**: `requests`
- **HTML cleanup**: `beautifulsoup4` + `lxml`
- **LLM extraction**: `google-genai` (Gemini 2.5 Flash, `response_mime_type=application/json`)
- **Notion**: `notion-client` 3.x (data sources API)
- **Config**: `python-dotenv`
- **Scheduler**: Windows Task Scheduler (`taskschd.msc`)
- **Bootstrap data**: an existing SQLite of 302 schools, narrowed to 8 by a checkbox in Notion

## Setup

1. Clone this repo.
2. Copy `.env.example` to `.env`, fill in `NOTION_TOKEN` (from <https://www.notion.so/profile/integrations>) and `GEMINI_API_KEY` (from <https://aistudio.google.com/apikey>).
3. In Notion, create the four databases (or replicate the schema described above) and share them with the integration.
4. Update the data source IDs near the top of `notion_adapter.py` to point at your own DBs.
5. `uv sync` then `uv run python daily_update.py` to do a manual run.
6. Register Windows Task Scheduler:

```powershell
$action = New-ScheduledTaskAction `
  -Execute "C:\jr-high-db-notion\.venv\Scripts\python.exe" `
  -Argument "daily_update.py" `
  -WorkingDirectory "C:\jr-high-db-notion"
$trigger = New-ScheduledTaskTrigger -Daily -At 7:30AM
Register-ScheduledTask -TaskName "jr-high-db-notion" -Action $action -Trigger $trigger
```
