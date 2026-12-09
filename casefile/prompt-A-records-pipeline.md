# Kickoff prompt: Records + Production Pipeline Manager

Paste everything below the line into a fresh Claude Code session in an empty repo.

---

You're helping me build **"casefile"**, an internal tool for a faceless YouTube channel. The channel publishes narrated police bodycam "case reconstructions" built only from footage that law enforcement agencies released through public records requests. I'm a senior DevOps/infra engineer (Kubernetes, Postgres, GCP/BigQuery, Python). Treat me as one and skip the basics.

## The business process this tool runs

1. **Discover cases.** Find newsworthy incidents (pursuits, felony arrests, unusual calls) from agency press releases, county booking logs and local news RSS.
2. **Request records.** Draft a public records request per case to a specific agency. Ask for BWC footage, dashcam, the 911 call, the CAD log and the incident/arrest report. Each state has its own statute and required fields:
   - Florida (start here): Fla. Stat. ch. 119. Anonymous requests are OK and no purpose is required.
   - Texas: Occ. Code §1701.661(a) requires the date, approximate time, specific location, and the name of at least one person in the recording.
3. **Track requests.** Each request moves through a lifecycle: drafted → approved → submitted → acknowledged → fee_quoted → paid → fulfilled | partially_fulfilled | denied | withdrawn, with follow-ups and appeals along the way. Agencies reply by email and through portals (GovQA, NextRequest, JustFOIA, or email only).
4. **Ingest footage.** Download from share links (often Axon Evidence.com), hash it, and store it with metadata.
5. **Pre-produce.** Transcribe with diarization, flag profanity for muting, and flag PII (spoken names, addresses, phone numbers, plates; faces later) for blur or mute. Sync multiple angles by audio cross-correlation. Draft a beat sheet and chapter list.
6. **Hand off** to a contract editor: an export package plus an editable timeline (FCPXML for DaVinci Resolve).
7. **Publish and learn.** Upload via the YouTube Data API and pull YouTube Analytics. Report ROI per agency and per case type: views per $ of fees, and views per day waited.

## Hard constraints

- **Human in the loop on every outbound request.** Nothing gets sent to an agency without my explicit approval in the UI or CLI. Enforce a per-agency rate limit (configurable; default 3 open requests per agency, 5 new per week). Agencies are already pushing back on creators who flood them with automated requests, and I don't want to be one of them.
- **No portal scraping or automated portal submission in v1.** v1 generates the request text and a checklist, and I submit manually. Email sending can come later, behind approval.
- **The PII and profanity flags are suggestions** that a human confirms. Store every flag with a confirmed/rejected status.
- Secrets live in env or a local secrets file that is gitignored. Nothing is committed.
- Every LLM-generated narration is labeled as a draft and keeps links to its source documents (report page, transcript timestamps), so every claim can be fact-checked.

## Scope for this session: v0, local-first

Before writing code, propose the architecture and data model and wait for my OK. My defaults, which you can push back on:

- Python 3.12, `uv`, Postgres (Docker Compose locally), SQLAlchemy + Alembic, Typer CLI first, then a small FastAPI + HTMX UI (a Kanban board of cases and requests).
- Tables: `agency` (state, name, portal_type, portal_url, records_email, fee_notes, median_days_to_fulfil computed from data), `case` (title, incident_date, location, geo, people, source_links, newsworthiness_score, status), `records_request` (case, agency, statute, body, state machine status, dates, fee_quoted, fee_paid, follow_up_at), `request_event` (append-only audit log of every status change and email), `asset` (file path or GCS URI, sha256, kind: bwc/dashcam/911/cad/report, duration, device_id, recorded_at), `transcript_segment`, `flag` (kind, t_start, t_end, payload, status), `video` (YouTube id, publish date, title/thumbnail variants), `video_metric` (daily snapshot).
- Request templates: Jinja2, one per state, with a validator that refuses to render if a state's required fields are missing.
- A state machine with explicit allowed transitions, enforced in one module, plus tests.
- Email ingestion (milestone 3): Gmail API pull from a dedicated label. An LLM classifier pulls out {request_id match, new_status, fee, due_date, download_links}. It always writes a `request_event` and, below a confidence threshold, puts the item in a review queue.
- Footage pre-production (milestone 4): faster-whisper with diarization (pyannote) → segments in DB. Profanity matching on a configurable wordlist → mute regions. Regex plus NER for PII → flags. Multi-angle sync via FFT cross-correlation of the audio tracks, with an offset table per case. FFmpeg for proxies.

## Milestones (stop after each and show me)

1. Repo skeleton, docker-compose (Postgres), models + migrations, state-machine module with tests, and seed data for ~10 Florida agencies. Leave portal URLs as `TODO` placeholders that I fill in. Don't invent URLs.
2. CLI: `case add`, `request draft <case> <agency>`, `request approve`, `request mark-submitted`, `request log-event`, `request due` (what needs follow-up today), `agency stats`.
3. Gmail ingestion plus a review queue.
4. Footage ingest + transcription + flags + angle sync, run on a sample public-domain video I'll provide.
5. Minimal web UI: a Kanban of cases, request detail with timeline, flag review with a video player that seeks to the flag.
6. FCPXML export of a pre-cut timeline with mute regions and blur markers.
7. YouTube Data/Analytics API sync to Postgres (and optionally BigQuery) plus an ROI report per agency and case type.

Write tests for the state machine, the template validator and the sync offset math. Keep a `DECISIONS.md` with the trade-offs you make. Ask me before adding any paid external service.
