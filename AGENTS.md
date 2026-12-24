# AI Agent Context & Operational Handbook (AGENTS.md)

> **For LLMs & AI Coding Assistants (Gemini, Claude Code, Codex, Cursor, Antigravity):**
> Read this document first. It defines the project's architecture, philosophy, operational procedures, and **the Scenario C Auto-Ingestion Protocol** for adding new topics/companies based on historical event patterns.

---

## 1. Project Purpose & Philosophy

This project (`tech-keynotes-calendar`) is an automated, serverless ETL data pipeline designed for a **Senior Data Engineer & Tech Enthusiast**. It continuously aggregates, enriches, and synchronizes tier-1 technology product showcases and premier data engineering conferences into a clean, subscribable Google Calendar / iCalendar (`.ics`) feed.

### Core Non-Negotiables:
1. **Zero All-Day Clutter:** Standard feeds (like Techmeme) publish all-day events that clutter the top of the calendar. This pipeline **strictly enforces exact broadcast hours** (e.g. 10:00 AM – 12:00 PM PT, normalized to UTC with `Z` suffix in RFC 5545).
2. **Zero Financial / Earnings Spam:** Aggressive negative keyword filtering removes quarterly earnings reports, shareholder meetings, SEC calls, and generic webinars.
3. **Dual Focus:**
   - **Consumer Tech & AI Flagships:** Apple Keynotes, Google I/O & Made by Google, Samsung Galaxy Unpacked, OpenAI DevDay, Microsoft Build, Meta Connect, Anthropic.
   - **Data Engineering & Cloud Infrastructure:** AWS re:Invent (CEO, Data & AI, Werner Vogels Keynotes), Databricks Data + AI Summit, Snowflake Summit, Google Cloud Next, NVIDIA GTC, Confluent Current.
4. **Rich Metadata:** Direct YouTube livestream links and webcast URLs are embedded into `LOCATION`, `URL`, and `DESCRIPTION`. Each event includes a 30-minute advance `VALARM` notification.

---

## 2. Scenario C: How AI Agents Must Add New Topics & Companies

When the user asks you to add a new company, event, or topic (e.g. *"Add Anthropic showcases"*, *"Add Figma Config"*, or *"Add Kafka Summit"*), you must execute the following 4-step protocol:

```text
User Request ("Add X")
       │
       ▼
[Step 1: Historical Research] ──► Search previous event months, time of day (PT/ET), and official YouTube handle
       │
       ▼
[Step 2: Schema Classification] ─► Map to category: "Hardware & Consumer Tech" | "Data & Cloud Infrastructure" | "AI & LLMs"
       │
       ▼
[Step 3: CLI Registration] ─────► Run `python -m src.manage add-channel` (auto-resolves YouTube channel ID & keywords)
       │                         and optionally `python -m src.manage add-event` for known future dates
       ▼
[Step 4: Verify & Deploy] ──────► Run test suite ──► Run pipeline ──► Commit (Conventional Commits) ──► Git Push
```

### Step 1: Research (confirmed facts only)
> **Hard rule: the feed publishes ONLY officially confirmed events.** Never add an event based on
> historical patterns, "usually in September", rumors, or aggregator sites. A curated event needs
> an official page (organizer's site/blog/YouTube) stating its date **and** start time, recorded as
> `source_url`. The loader rejects entries without it. If only conference dates are known, add it to
> `watchlist` (not published) instead. Past history is useful only to know *where to watch*.
1. Find the official YouTube handle (e.g. `@anthropic-ai`, `@Figma`, `@OpenAI`) so scheduled streams are picked up automatically.
2. Check the organizer's official site for an announced keynote date and start time.

### Step 2: Auto-Registration via CLI Tool
Do NOT edit YAML manually when possible; use the built-in management CLI:

```bash
# 1. Register the company / channel for continuous monitoring
.venv/bin/python -m src.manage add-channel \
  --company "Anthropic" \
  --handle "@anthropic-ai" \
  --category "AI & LLMs"

# 2. ONLY if the keynote date AND start time are officially announced:
.venv/bin/python -m src.manage add-event \
  --title "Anthropic: Frontier Showcase" \
  --company "Anthropic" \
  --category "AI & LLMs" \
  --start-time "2026-10-22T10:00:00-07:00" \
  --stream-url "https://www.youtube.com/@anthropic-ai/streams" \
  --source-url "https://www.anthropic.com/events/<official-announcement>" \
  --description "Official live keynote revealing next-generation Claude models and developer APIs."
```

### Step 3: Verification & Atomic Push
```bash
# 1. Verify tests pass
.venv/bin/python -m unittest discover tests

# 2. Run pipeline locally to verify output
.venv/bin/python -m src.main

# 3. Commit with Conventional Commits (public/ is gitignored and built on CT 107)
git add config/
git commit -m "feat(sources): add Anthropic live monitoring and keynote tracking"

# 4. Push to remote (CT 107 pulls automatically on its systemd timer)
git push origin main
```

---

## 3. Mandatory Git Commit Standards (State-of-the-Art)

1. **Commit on Every Modification:** Never leave unstaged or uncommitted code after finishing a task.
2. **Conventional Commits 1.0.0 Specification:**
   `<type>(<optional-scope>): <imperative summary>`
   - `feat:` New features or extractors
   - `fix:` Bug fixes (e.g. timezone offsets, parsing edge cases)
   - `docs:` Documentation updates
   - `chore:` Routine maintenance or dependency bumps
   - `ci:` CI/CD & GitHub Actions workflows
   - `data:` Keynote registry updates
3. **Git Hook Verification:** A client-side hook in `.githooks/commit-msg` automatically validates every commit.

---

## 4. Directory Structure & File Map

```text
/Users/luca/tech-keynotes-calendar/
├── .githooks/
│   └── commit-msg            # Client-side hook enforcing Conventional Commits
├── config/
│   ├── sources.yaml          # Monitored YouTube channel IDs, Techmeme filter rules, canonical company hours
│   └── curated_events.yaml   # Verified annual flagship keynotes and data engineering summits
├── src/
│   ├── manage.py             # CLI for adding channels, auto-resolving YouTube IDs, and adding events
│   ├── models.py             # KeynoteEvent dataclass & RFC 5545 iCalendar component builder
│   ├── extractors/
│   │   ├── curated.py        # Parses config/curated_events.yaml
│   │   ├── techmeme.py       # Techmeme ICS → printed *leads* only (date-only, sometimes off by a day; never published)
│   │   └── youtube.py        # Scheduled live streams, timed by YouTube's liveBroadcastDetails.startTimestamp
│   ├── pipeline.py           # Ingestion, deduplication, stream enrichment, and chronological sorting
│   ├── generator.py          # Generates public/tech_events.ics, public/events.json, and public/health.json
│   └── main.py               # Main CLI entrypoint
├── tests/
│   └── test_pipeline.py      # Unit tests (parsing, timezone awareness, RFC 5545 compliance)
├── public/                   # Generated at runtime (gitignored; served by Nginx on CT 107)
│   ├── tech_events.ics       # Subscribable WebCal iCalendar feed
│   ├── events.json           # JSON API output
│   └── health.json           # Pipeline health & uncovered leads report (monitored by Uptime Kuma)
├── docs/tasks/               # Task plans and INDEX.md
├── requirements.txt          # Python dependencies
├── README.md                 # User-facing guide and calendar subscription instructions
└── AGENTS.md                 # Primary multi-model instruction manual
```

### Production Deployment (Mini PC Homelab)
- Runs headless on Proxmox `CT 107` **`keynotes`** (`10.10.10.67`, Debian 13, `/srv/keynotes`) via `keynotes-sync.timer` (systemd) + Nginx, exposed publicly via `CT 102` Caddy at `https://keynotes.bazzetto.duckdns.org` (`/tech_events.ics`, `/events.json`, `/health.json`).
- **No GitHub Pages / No Web UI**: GitHub is used only as Git remote; feeds are generated and served exclusively from `CT 107`.

---

## 5. AI Change Log & Settings History

| Date (UTC) | Agent / Model | Action Taken | Rationale |
| :--- | :--- | :--- | :--- |
| 2026-09-06 | Antigravity (Gemini) | Initial pipeline creation | Established architecture, extractors (Techmeme, YouTube, Curated), RFC 5545 generator, GitHub Actions, and Web UI. |
| 2026-09-06 | Antigravity (Gemini) | Workspace relocation | Migrated project to `/Users/luca/tech-keynotes-calendar`, created `AI_CONTEXT.md` & `CLAUDE.md`. |
| 2026-09-06 | Antigravity (Gemini) | Conventional Commits enforcement | Added `.githooks/commit-msg`, upgraded `.github/workflows/sync_calendar.yml` with dynamic meaningful commit generation. |
| 2026-09-06 | Antigravity (Gemini) | Scenario C Management CLI | Created `src/manage.py` with automatic YouTube channel ID resolution and documented historical pattern inference recipe. |

| 2026-09-06 | Antigravity (Gemini) | Add Anthropic & Claude tracking | Registered Anthropic YouTube channel ID, added Claude keywords to Techmeme filter, and registered Autumn 2026 and Spring 2027 keynotes. |

| 2026-09-06 | Antigravity (Gemini) | Add Copilot, Oracle & Airflow | Added GitHub Universe, Oracle CloudWorld, Airflow Summit, and M365 Copilot keynotes with live YouTube feeds and Techmeme keyword filters. |

| 2026-09-06 | Antigravity (Gemini) | Decouple build from main | Removed automated bot commits to main; pipeline publishes exclusively to gh-pages to ensure 100% human-authored main branch. |

| 2026-09-06 | Antigravity (Gemini) | Remove redundant CLAUDE.md | Consolidated all agent guidelines into single authoritative AI_CONTEXT.md file. |
| 2026-10-04 | Claude Code (Opus 5.5) | Confirmed-only data policy | Removed guessed curated dates (e.g. OpenAI DevDay listed Oct 6, actual Sep 29), required `source_url`, dropped past events, YouTube now uses real scheduled start (was upload time), Techmeme demoted to unpublished leads, dedup by ±2h instead of same day. |
| 2026-11-28 | Claude Code (Opus 5.5) | Rename to AGENTS.md | Renamed AI_CONTEXT.md to AGENTS.md (standard file read by Antigravity/Gemini, Codex, etc.); CLAUDE.md only imports it with `@AGENTS.md`. |
| 2026-12-24 | Antigravity (Gemini) | Remove Web UI, GitHub Actions & GitHub Pages | Service runs headless on mini PC `CT 107` (`https://keynotes.bazzetto.duckdns.org`); removed `index.html`, CI workflow, `gh-pages`, and untracked `public/`. |
| 2026-12-24 | Antigravity (Gemini) | Stabilize healthcheck & reduce alert noise | Separated transient `warnings` from critical `errors` (≥50% YouTube failure threshold), added feed circuit breaker in `src/main.py`, tightened Techmeme keywords, and added company alias matching in `find_unverified_leads()`. |
| 2026-12-24 | Antigravity (Gemini) | Optimize YouTube extractor & cleanup | Fixed duplicate `[Company]` / URL in YouTube events, parallelized channel fetching (`ThreadPoolExecutor`), added `/streams` tab discovery and 7-day `.cache/youtube_non_live.json` cache, removed dead config fields (`canonical_time`, `canonical_tz`, `livestream_hub`) and unused `pytz`. |
| 2026-12-24 | Antigravity (Gemini) | Refresh 2027 curated events & watchlist | Removed expired 2026 curated events and watchlist entries, added Samsung: The First Look 2027 (Jan 4, 2027 19:00 PST), added confirmed 2027 watchlist conferences (Microsoft Build, Oracle AI World, AWS re:Invent), and made curated loading test resilient to empty event lists. |
