# Decisions

Trade-offs made while building casefile. Newest at the bottom of each section.

## Architecture (approved 2026-12-06)

- **Stack**: Python 3.12, uv, Postgres 17 (Docker Compose, bound to 127.0.0.1), SQLAlchemy 2.0
  typed models, Alembic, psycopg 3, Typer CLI → FastAPI + HTMX later. Ruff + pyright.
- **Project root** is `casefile/` inside the `bwc` monorepo (git root is `bwc/`).
- **Enums are varchar + CHECK**, not native PG enums: Alembic enum migrations are painful and
  the lifecycle will evolve. Python `StrEnum`s in `enums.py` are the source of truth;
  `enum_check()` derives the CHECK constraints.
- **IDs**: bigint `GENERATED ALWAYS AS IDENTITY`. Cases also have a human `slug` for the CLI.
- **`cases` not `case`**: `case` is an SQL reserved word; plural avoids quoting in hand SQL.
- **No PostGIS** in v0: plain lat/lon with range CHECKs.
- **Asset storage** is a URI (`file://` now, `gs://` later).

## Request lifecycle (`src/casefile/lifecycle.py`)

- The module is the **only writer of `records_request.status`**; each change writes a
  `request_event` in the same transaction. The caller owns commit.
- Changes from the original spec:
  - `partially_fulfilled` is **not terminal**: Florida agencies deliver in installments.
    It can go to `fee_quoted` (next installment), `fulfilled`, or `appealed`.
  - Added `appealed` (from `denied` / `partially_fulfilled`).
  - Added `closed_abandoned` (agency closed it, e.g. unpaid fee quote).
  - `acknowledged` is skippable.
  - `fee_quoted → fulfilled | partially_fulfilled` is allowed (fee waived) so we never record a
    fake `paid` step.
  - `withdrawn` is reachable from every pre-submit and open-with-agency state. `denied` is
    closed but appealable; it cannot be withdrawn.
  - Follow-ups are events + `follow_up_at`, not states.
- Status buckets: `PRE_SUBMIT`, `OPEN_WITH_AGENCY`, `CLOSED` partition all statuses (test
  enforces it, so a new status cannot be added without being classified).
- **Human-only targets**: drafted, approved, submitted, paid, appealed, withdrawn. The LLM
  email classifier (M3) may only record agency-side outcomes.
- **Approval binds to content**: approve stores `approved_body_sha256`. `edit_body()` on an
  approved request reverts it to `drafted`. Submit re-hashes the body and refuses on mismatch,
  which also catches edits made outside the lifecycle (raw SQL). A DB CHECK requires the hash
  for every status other than drafted/withdrawn.
- **`request approve` will require a TTY** (M2) with no `--yes` flag, so no script or agent
  can approve. The web UI will need an authenticated POST.

## Rate limits (`src/casefile/ratelimit.py`)

- Defaults: 3 open per agency, 5 new per rolling 7 days; per-agency override columns
  `agency.max_open` / `agency.max_new_per_week` (NULL = default).
- "Open" = `OPEN_WITH_AGENCY` (submitted, acknowledged, fee_quoted, paid, partially_fulfilled,
  appealed). "New" = `submitted_at` within the trailing 7 days, regardless of current status.
- Checked at **approve** (counting approved-but-unsubmitted requests too, so you can't stockpile
  approvals) and again at **submit** (counting only real submissions).
- Serialized with `SELECT … FOR UPDATE` on the agency row.
- **Override**: allowed only for a human with a non-empty reason; writes a
  `rate_limit_override` event with the violations. Chosen over a hard block because there are
  legitimate cases (agency asks for a request to be split), and the audit trail makes overuse
  visible.

## Audit log

- `request_event` is append-only, enforced in Postgres by triggers that reject UPDATE, DELETE
  and TRUNCATE. `gmail_message_id` is UNIQUE so email ingestion (M3) is idempotent.

## Data model notes

- `request_item` (one row per record kind per request) makes partial fulfilment and per-kind
  ROI queryable.
- `case_person` (name, role) instead of a JSON blob: the Texas template needs a named person,
  and the names will seed spoken-name PII detection (M4).
- `cases.disposition_status` + `records_request.denial_basis` exist because Florida denials will
  mostly cite §119.071(2)(c) (active criminal investigative info) or §119.071(2)(l) (BWC
  recorded in a residence / health facility / place with an expectation of privacy). Verify the
  statute text before relying on it in templates.
- `agency_stats` is a **view** (median days to fulfil, open counts, fees), never stored.
- `script_draft.is_draft` defaults true; `script_citation` has a CHECK that each citation
  actually points at a source (asset+time, report page, or URL).

## Seeds

- 11 Florida agencies. `portal_url = 'TODO'`, `portal_type = 'unknown'`, `records_email` NULL:
  deliberately not filled in; verify on official sites. Seeding is idempotent and never
  overwrites a row that already exists.

## Testing

- Pure state-machine tests need no DB. DB tests run against `casefile_test` (created by the
  compose init script), with the schema rebuilt from the real migrations each run so the
  triggers and view are tested too. Each test runs in a rolled-back transaction.
- Not yet covered: a true two-session concurrency test for the agency row lock.

## Local credentials

- Compose uses `casefile/casefile`, bound to 127.0.0.1 only. Real secrets (Gmail OAuth,
  YouTube, HF token) go in `.env` / `.secrets.toml`, both gitignored.

## Milestone 2: templates + CLI (2026-12-06)

### Templates (`src/casefile/render.py`, `src/casefile/templates/`)
- One Jinja template per state plus a shared `_items.j2` for record-kind wording.
  `StrictUndefined`, so a typo in a template fails tests instead of silently rendering blank.
- Validation is a list of declarative `Rule`s per `StateSpec`, run on a plain `DraftInput`
  (no DB) so it is unit-testable. Errors block rendering; warnings are shown. All errors are
  reported at once, not one per attempt.
- Common errors: no record kinds, no incident date, missing/invalid reply-to, future date.
- **FL**: no statutory fields. Missing location / time (when BWC requested) are warnings.
  Anonymous by default: signs only if `CASEFILE_REQUESTER_NAME` is set.
- **TX**: §1701.661(a) date, approximate time, specific location and a named subject are
  errors **only when BWC is requested**; 911/CAD/report-only requests go under ch. 552
  alone and the statute string drops the Occupations Code. "Specific location" is a heuristic
  warning (needs a street number or an intersection marker).
- Letters ask for native-format files, redaction of only the exempt portion with the
  specific exemption cited, and an estimate above `CASEFILE_FEE_ESTIMATE_THRESHOLD`.
  Deliberately no statute subsection citations in the letter body until verified.
- **Only subjects (fallback: officers) are named in outbound text.** Requests are public
  records and some portals publish them; victims/witnesses never leave the DB (Marsy's Law in
  FL). Enforced in `build_input()` and again inside `render()`.

### Lifecycle additions
- `create_draft()` (creation event `∅ → drafted`, one `request_item` per kind),
  `update_fields()` (whitelisted data fields only, old/new values in the event),
  `set_item_status()`, `add_note()`. New event kinds `field_update`, `item_update`
  (migration 0002 rewrites the CHECK by hand; `test_schema.py` guards enum ↔ CHECK drift
  since autogenerate cannot).
- Follow-up clock: entering any open-with-agency status sets
  `follow_up_at = now + CASEFILE_FOLLOW_UP_DAYS` (default 10); closing clears it. An explicit
  `--follow-up` on the same `log-event` wins.

### CLI
- `request approve` requires stdin **and** stdout to be a TTY and asks you to type the request
  id (not y/N). There is no `--yes`. A rate-limit override is only possible interactively
  (on approve, and on `mark-submitted --override-reason`).
- `mark-submitted` is not TTY-gated: it records a fact, and approval is the gate. It accepts
  `--at` for backdating (future times refused).
- `log-event` applies everything in one transaction: transition → field updates → item
  outcomes → note. `--status paid` without `--fee-paid` assumes the quoted amount.
- `request draft` refuses a second live request for the same case+agency without `--force`,
  and previews rate-limit usage.
- `request show --body` prints raw text for `| pbcopy`. Request text is always printed with
  Rich markup disabled (bodies can contain `[brackets]`).
- `request due`: follow-ups and deadlines up to end of today (local tz, `--days N` to look
  ahead) plus approvals older than `CASEFILE_APPROVED_STALE_DAYS`.
- Added beyond the spec because the flow needed them: `case edit/add-person/list/show`,
  `request show/list/edit/rerender`, `agency list/edit`. `agency edit` only accepts https URLs.
- `$EDITOR` handling is our own (Typer now vendors Click privately).
- Added `cases.incident_ref` (agency case/report number), the single best locator for records.

## Milestone 3: email ingestion + review queue (2026-12-07)

### LLM provider
- **OpenRouter** (user's choice), called with plain `httpx` against the OpenAI-compatible
  `/chat/completions`; no SDK. Key from `OPENROUTER_API_KEY` in `.env` (SecretStr, never logged).
- Default model `anthropic/claude-sonnet-5.5` (≈ $0.008 per agency email measured live; ~2.2k
  tokens in / 350 out). `CASEFILE_LLM_MODEL=anthropic/claude-haiku-5.5` is ~20x cheaper if
  accuracy holds up on real mail.
- Every call sends `provider: {require_parameters: true, data_collection: "deny"}`: only
  providers that honour the JSON schema, and none that retain/train on prompts. Agency email
  contains names; this is the minimum bar for sending it to a third party.
- **No `temperature`**: Sonnet 5.5 on OpenRouter does not accept sampling params, and with
  `require_parameters` that produced a 404 "no endpoints" (found in the live test).
- Structured output via `response_format: json_schema` (strict). The schema cannot express
  human-only statuses (`paid`, `approved`, …), so the classifier literally cannot propose them.

### Pipeline (`src/casefile/mail/`)
- store → deterministic match → LLM classify → **verify** → auto-apply or queue.
- **Idempotency** moved from `request_event.gmail_message_id` (UNIQUE) to
  `inbound_email.message_id`: one email legitimately produces several events (status +
  fields + items), which the unique column forbade. Events link via `inbound_email_id`.
- Raw `.eml` and attachments are written under `CASEFILE_DATA_DIR/inbox/` (gitignored);
  attachment filenames are sanitized (no path traversal). PDF attachments are text-extracted
  with `pypdf`, because fee invoices usually arrive as PDFs (confirmed in the live test: the fee
  and pay-by date came from the PDF).
- **Matching**: Gmail thread of an already-matched email → agency ref number appearing as a whole
  token → else the LLM chooses among candidates (submitted-or-later, not closed > 120 days),
  sender-domain matches listed first. A deterministic match always wins; LLM disagreement
  sends the email to review.
- **Verification (anti-hallucination / anti-injection)**, each failure = a review reason:
  links must be in the email's own link set (hallucinated ones are dropped); evidence quotes
  must appear verbatim (whitespace/case/curly-quote/ellipsis tolerant); the fee must appear as a
  number in the text; denial basis verbatim; due date not before the email; request id must be
  one we offered; claims need evidence; items marked delivered need a fulfilment status (added
  after the live test, where an invoice was read as "bwc partial").
- **Auto-apply** only if confidence ≥ `CASEFILE_CLASSIFY_THRESHOLD` (0.85; confidence =
  min(match, status) when the status changes) and there are no review reasons and the transition
  is legal. `CASEFILE_AUTO_APPLY=false` queues everything.
- **Every matched email writes a `request_event`** (`email_in`, actor `system`), applied or
  queued. Unmatched emails cannot (no request yet): the event is written when a human assigns
  one with `inbox accept --request`.
- Actor attribution: auto-applied changes are `llm` with `actor_name` = model id and a
  confidence; accepted proposals are `human` (the reviewer), even when the LLM proposed them.
- Victims/witnesses are not included in the candidate descriptions sent to the LLM.

### Gmail
- `gmail.readonly` scope only; dedupe is in our DB, so we never modify the mailbox. Messages
  are fetched by label (`CASEFILE_GMAIL_LABEL`, default `casefile`): set a Gmail filter to apply
  it to agency mail. OAuth desktop-client JSON at `.secrets/gmail_client.json`, token at
  `.secrets/gmail_token.json` (both gitignored, token chmod 600).
- `inbox import` runs the same pipeline on `.eml` files: useful before Gmail is set up and
  for mail that arrived elsewhere.
- One DB transaction per email, so one bad email never loses the rest of a batch.

### Not done yet
- Downloading records from extracted links (milestone 4 ingests them).
- No scheduler: run `casefile inbox pull` from cron/launchd when you want it periodic.

## Milestone 4: footage ingest, transcription, flags, angle sync (2026-12-07)

### Storage (`media/store.py`)
- Originals are **content-addressed** (`data/media/originals/<sha[:2]>/<sha><ext>`) and made
  read-only; `asset.sha256` is UNIQUE, so re-adding a file is a no-op and the same file
  cannot silently belong to two cases. Copies use an APFS clone (`cp -c`) on macOS, so a
  30 GB export takes no extra disk; `--move` is available. The copy is re-hashed before it
  is committed.
- Derivatives per asset: 16 kHz mono WAV (ASR + sync) and a 720p H.264 faststart proxy for
  the browser player in M5. Built in their own transaction, so a failed ffmpeg run never
  loses the asset row.
- **Metadata hints are never promoted to facts.** Axon-style filename serials/timestamps and
  container `creation_time` are stored as hints and shown; `device_id` / `recorded_at` are
  only set by a human (`asset edit`). Container times are often export times, and a wrong
  `recorded_at` would corrupt the sync sanity check. Muxer tags (`Lavf…`) are ignored.
- `asset fetch` downloads **direct file links only** (https, size-capped, sanitized
  filename). HTML responses are refused with a message: Evidence.com share pages and portals
  need a human, consistent with "no portal automation in v1".

### Transcription (`media/transcribe.py`)
- **faster-whisper `large-v3-turbo`**, int8 on CPU by default: 2.5× realtime on the M4 for
  a 54 s clip including model load. `CASEFILE_WHISPER_DEVICE=mps` (CTranslate2's experimental
  Metal backend, float16) measured 4.0× with an identical transcript; kept opt-in because
  it is marked experimental.
- Audio is decoded by our ffmpeg and passed as an array. faster-whisper's own PyAV decode path
  crashed with the installed PyAV (`metadata_errors` kwarg removed), found in the live run.
- `vad_filter=True` and `condition_on_previous_text=False` to cut the classic Whisper
  failure modes on long silences (hallucinated sign-offs, repetition loops).
- Whisper is primed with the case's names (`initial_prompt`), all roles, so names are spelled
  the way the name detector looks for them. Local model only; nothing leaves the machine.
  Disable with `CASEFILE_ASR_PROMPT_NAMES=false`.
- **Diarization (pyannote) is optional**: extra `diarize` (pulls torch), needs a free HF token
  and accepting the gated model's terms. Without a token, transcripts have no speaker labels
  and the CLI says so. pyannote telemetry is opted out. The code handles both 3.x and 4.x
  APIs, and the speaker assignment is unit-tested with fakes.
- **Speaker labels never cost a transcript.** Found live: with `HF_TOKEN` set but the extra
  not installed, a 15-minute file transcribed for 6 minutes and then crashed on `import torch`,
  losing the work. Now the CLI loads the pipeline *before* transcribing (missing extra, gated
  model, bad token → "speaker labels off: …" and it carries on), and if diarization still
  fails mid-run the transcript is stored without speakers and the error is kept in
  `meta.transcript.diarize_error`.
- A blank secret (`HF_TOKEN=` / `OPENROUTER_API_KEY=`) counts as unset, and the test suite
  blanks both, so a developer's real keys in `.env` never reach a test (they did before: env
  vars beat `.env`, but nothing overrode these two).
- Speaker assignment is per **word** (max overlap, else nearest turn within 0.5 s) and
  Whisper segments are split at speaker changes; Whisper often puts two speakers in one
  segment (seen live: "me. Dispatch, run tag …").
- `--force` re-transcription deletes pending suggestions (they cite old segment ids) but keeps
  every human decision.

### Flags (`media/flags.py`): suggestions only
- Detectors work on a token stream (each word: text, char span, time) and favour recall.
  A false positive costs one click; a missed name or plate costs a takedown.
  - **Profanity**: a packaged wordlist (`exact`, `stem*`, `*infix*`, multi-word), accent- and
    case-insensitive, including slurs and common Spanish; censored tokens (`f***`) always
    match. Override with `CASEFILE_PROFANITY_WORDLIST`.
  - **Names**: every case person **except officers** (public officials on duty; flagging them
    floods review), full-name runs first, then single first/last names. Plus spaCy
    `en_core_web_sm` PERSON entities (local), minus officer names.
  - **Regex**: phone, SSN, street address, apartment/lot/suite, plate-like tokens, FL DL.
    Not "unit N": on police radio that is a call sign.
  - **Spoken patterns**: phonetic-alphabet runs (NATO + APCO: "Adam Boy Charles 1234") →
    plate; 7+ spoken digits → other PII.
  - **Context triggers**: after "date of birth?", "what's your name?", "number is",
    "tag", "address"… the following words up to the end of the answer's sentence, which may
    be the *next segment* (other speaker) if it starts within 6 s.
- Precedence: a precise detector beats a context window of the same kind (keeps regions
  tight); NER PERSON inside a phonetic run is dropped; a bare digit run is dropped where a
  specific detector explains it. Same-kind hits that touch are merged.
- Stored with padding (profanity 0.1 s, PII 0.25 s: Whisper word timings jitter) and the
  raw times, text, transcript context, segment ids, detectors and `action: mute` in payload.
- **Review semantics**: re-running detection replaces only *pending* suggestions; confirmed
  and rejected flags are never touched, and a new suggestion that is ≥50% covered by a human
  decision of the same kind is not created again (rejections stick). Re-deciding is allowed;
  every decision is appended to `payload.history` with who/when/note. Manual flags are
  confirmed on creation. The DB CHECK `reviewed_iff_decided` already ties status to
  `reviewed_at`.
- Live run fixes (synthetic two-angle stop, real Whisper): Whisper splits `813-555-0142`
  into `813` `-555` `-0142`, so tokens are glued back for regexes; Q→A across segments for
  DOB/name; sentence-end stop for context windows; `goddam*` (missed "goddammit").
- Faces/plates *on screen* (blur) are not detected yet ("faces later" in the spec);
  `action` is in the payload so M6 can tell mute from blur.

### Sync (`media/sync.py`)
- Convention: `t_asset = t_ref + offset_s` (so a later-starting angle has a negative offset;
  `asset_start_in_ref = -offset`). Offsets compose along chains (`compose`).
- Two stages: **coarse** cross-correlation of onset envelopes (log-energy rises at 100 Hz),
  scored as a z-score (Pearson-like correlation over the overlap × √overlap) so short true
  overlaps are not beaten by chance alignments over long ones; then **fine** GCC-PHAT on raw
  8 kHz audio in a 6 s window around the coarse estimate, with parabolic interpolation
  (sub-sample). The fine result must land within 30 ms of coarse, otherwise coarse (10 ms) is
  used and a note is stored. Cheap for hour-long files (envelopes are 360k samples/hour).
- Confidence = coarse peak / best peak outside ±0.5 s. Unrelated audio measures 1.0–1.5;
  true matches 3–20+. Below `CASEFILE_SYNC_MIN_PEAK_RATIO` (2.0) the offset is stored with
  `confident = false` and flagged LOW in the CLI.
- **Multi-angle**: greedy placement from the reference (default: longest track), always
  taking the most confident alignment from any already-placed track, so an angle that never
  overlaps the reference is placed through one that overlaps both (`via` in meta).
- **Clock drift** is measured (fine alignment near both ends of a long overlap) and reported
  in s/hour; a note is added if it exceeds a frame over the overlap. One offset per asset is
  stored (the mid-overlap value); per-section re-sync is not implemented.
- If both assets have a human-set `recorded_at`, the metadata-implied offset is stored next
  to the audio one and disagreements > 2 s are shown (camera clocks are often wrong; audio
  wins).
- 911 calls are excluded from sync by default (phone audio rarely overlaps the scene
  audio); `--include-911` opts in.
- Measured: synthetic tests recover offsets to < 1 ms (sub-sample at 8 kHz) and 100 ppm drift
  to ±0.05 s/h; the live two-angle run found −3.6999 s for a true −3.7 s (confidence 12.9).

- **Clock fallback.** When audio finds nothing usable (peak ratio under the minimum) and both
  clips have an operator-set `recorded_at`, the stored offset comes from the clocks
  (`method = "recorded_at"`, still `confident = false`) and the audio guess is kept in
  `meta.audio_offset_s`. A confident audio result always wins over the clocks. Found live:
  on the CBP Brownsville release the two angles' shared minutes are silent pre-event buffer,
  so audio gave a meaningless +14.56 s; the burned-in clocks give −1.93 s.

### Live run on real footage (CBP, public domain)
- Source: CBP's Brownsville, TX use-of-force release (DVIDS 959630; a federal work, so
  public domain). 15 min, 1080p60, edited by the agency: narrated intro, captions, redaction
  blur, title cards, and two camera segments. Fetched with `asset fetch` (812 MB direct mp4).
- Whisper large-v3-turbo on CPU: 3.6× realtime on the whole release, 3.0× on a 9-minute
  angle. Checked against the agency's burned-in captions: accurate on clear speech, Spanish
  commands ("no se mueva") transcribed inside an English file. Errors at the chaotic moment
  ("Shots fired, one subject hit in the stomach" → "Don't get hit in the stomach!") and a
  repeated "EMS." over radio noise.
- Flags: all 8 profanity suggestions real, none missed (grep of the transcript). Names:
  first pass had 7 NER suggestions, 6 wrong ("Border Patrol", "Subject", "Driver.", "Nah,",
  "Camera's", "and.04 miles"), plus "18 USC 111" as a plate. Fixed: a NER hit made only of
  role/agency/radio words (`data/not_names_en.txt`) or containing digits is dropped, and
  statute citations (USC, CFR, "Title N", "section", §) are not plates. Second pass: 8
  profanity + 1 name ("Bill,", plausibly a real first name).
- The same audio transcribed as a 9-minute cut lost one profanity hit that the full-file run
  found (Whisper's segmentation depends on context). This is why review is per angle.
- No public-domain release found with separately published, audio-overlapping angles: CBP
  publishes one edited compilation, and Bisbee (DVIDS 962405) intercuts cameras every few
  seconds. Audio sync on real multi-angle footage waits for files from an actual request.

### Diarization on real audio (after the HF terms were accepted)
- pyannote community-1 on the 9-minute CBP angle: 2 speaker clusters for a scene with several
  agents, the subject and radio traffic. Labels track turn-taking well, but "SPEAKER_01" is a
  voice cluster, not a person; treat labels as hints in review, never as identities.
- **Runs on the Apple GPU by default** (`CASEFILE_DIARIZE_DEVICE=auto` → mps, else cpu;
  `PYTORCH_ENABLE_MPS_FALLBACK=1` for missing ops). Measured on 3 min of the real clip: CPU
  101 s, MPS 26 s, identical turns. The whole angle went from 480 s (CPU) to 214 s including
  Whisper. Unlike Whisper's MPS path (an experimental backend, so opt-in), this is plain
  PyTorch MPS and it gave identical output.
- **Stray-word smoothing.** Speakers are assigned per word, and turn boundaries are fuzzy by a
  few hundred ms, so live output had sentences losing their last word ("…stop the" | "wound.")
  and "You're" | "okay." split between two people. A lone word under 0.6 s is now given to
  its larger neighbour run within the segment. Cost: a genuine one-word reply inside the same
  Whisper segment goes to the other speaker.
- **Whisper is seeded** (`ctranslate2.set_random_seed(0)`). Its temperature fallback re-decodes
  by sampling when a window looks bad; two unseeded runs of the same file gave different text
  and timing ("Subject is conscious, breathing." at 5:43 vs "Subject is conscious." at 5:57).
  With the seed, repeated runs on a real 3-minute clip are identical.

### Schema
- Migration 0004: `sync_offset.confident` and `sync_offset.meta` (coarse/fine, drift, via,
  metadata offset). Flags and transcripts needed no changes.

### Not done yet
- Beat sheet / chapter list (spec step 5) belongs with the LLM drafting work; not in M4's
  scope.
- Installing the extra adds torchcodec, whose ffmpeg libs clash by name with PyAV's bundled
  ones (macOS prints "Class AVFFrameReceiver is implemented in both …"). Harmless here: we
  decode with the ffmpeg CLI and pass arrays. pyannote also prints its own banner when the
  model is gated.

## Milestone 5: web UI

- **FastAPI + Jinja, server-rendered, plain forms.** The spec suggested htmx; I vendored it,
  then used none of it (every interaction is a form post, plus one ~200-line vanilla JS file
  for the player), so it was removed. Nothing is loaded from a CDN.
- **Same rules as the CLI, enforced in the same place.** Every write calls the functions the
  CLI uses (`lifecycle.transition`, `update_fields`, `add_note`, `prep.review_flag`,
  `add_manual_flag`). Approval in the UI keeps the CLI's ceremony: you type the request id;
  the approval binds to the body hash; rate limits apply and an override needs a reason
  that is logged. "Approve" and "submitted" are not offered in the generic status form.
- **Each write runs in a savepoint**, so a refused action (illegal transition, rate limit)
  rolls back alone and the page shows why.
- **Access control (the UI can approve outbound requests):** binds to 127.0.0.1 only; the
  Host header must be loopback (stops DNS rebinding); a random per-run token in the printed
  link is exchanged for an HttpOnly, SameSite=Strict cookie (stops other sites and other
  local users); non-GET requests must be same-origin (Origin / Sec-Fetch-Site). The token
  changes every run. Limitation: a process running as you that can read the printed link can
  act as you, exactly as it could run the CLI. The CLI's approve is stricter (needs a TTY).
- **Video**: the 720p proxy from M4 is served with HTTP Range support, so seeking is instant
  and nothing is re-encoded. Jumping to a flag starts 1.5 s before it and (optionally) stops
  1 s after. Mute preview mutes confirmed *and* suggested regions while playing.
- **XSS**: transcript text is untrusted (it is whatever people said on camera, and later
  email bodies). The page embeds it as JSON via Jinja's `tojson` (escapes `<`, `>`, `&`) and
  the script inserts it with `textContent` only. Tested with a `</script>` payload.
- **Not in M5**: the email review queue is still CLI-only (`casefile inbox review`); no
  drag-and-drop on the boards (a dropdown moves a case; request stages only move through
  the state machine forms).
- **Found while testing the UI (real footage):** where the agency's caption reads "No te
  muevas cabrón / Don't move asshole", Whisper wrote "Go in your fucking house." The file
  was detected as English, and Whisper in English mode tends to translate or reinvent
  Spanish speech. The profanity still got flagged (by luck). Fix candidates for later:
  per-segment language detection, or a second Spanish pass over low-confidence segments.

## Revised plan after M5: hand-off to the Remotion side (agreed 2026-12-07)

The spec's M6 (FCPXML) and M7 (YouTube) were written before the production side existed.
`../style-guide` ("bwc-overlays", Remotion) now defines what an episode is built from: a case
file on the incident clock, an edit plan in video time, and media by source id. Decisions:

- **Edits happen entirely in Remotion.** FCPXML is dropped. If an NLE pass is ever needed, the
  M7 cut list converts to OpenTimelineIO, which has adapters for FCPXML / Premiere XML / EDL.
- **Muting is silence with a 20 ms fade**, applied to the audio before footage leaves
  casefile (no bleep; the style guide bans "BLEEP" stamps). The renderer never receives
  uncensored audio and draws the mute tag from the same exact windows.
- **Narration voice: ElevenLabs TTS** (paid; approved by the owner). Lands in M7. Key in
  `.env` as `ELEVENLABS_API_KEY`, never committed. Every TTS take records the draft id and
  its citations, so narration stays labeled draft with its sources.
- **The cut list is written in casefile's web UI**, next to the synced footage and flags.

Revised milestones:

- **M6, case-file export.** `casefile export <case>` writes a bundle Remotion reads as-is:
  `case.json` (validated against the JSON Schema generated from the style guide's zod schema),
  `media/<sourceId>.mp4|.m4a` (constant-frame-rate mezzanine with confirmed mutes applied),
  and `manifest.json` (hashes, versions, which flags and offsets went in). Adds the data the
  export needs and casefile lacked: incident clock (t0, timezone), on-screen role labels,
  speaker → person mapping, source wearer, timeline events, and a per-source redaction
  sign-off. An export checklist separates blockers from warnings.
- **M7, cut list + episode composition.** Shots (source, incident-time in/out, layout),
  overlay cues (overlay budget enforced in code), narration blocks (ElevenLabs, draft-labeled,
  cited). Remotion gains an `Episode` composition; `casefile render` drives it.
- **M8, face/plate redaction.** Local detector + tracker → `redactions[]`, reviewed like flags.
  Until then export needs an explicit per-source "reviewed, no redaction needed" sign-off.
- **M9, YouTube Data/Analytics sync + ROI** (the spec's old M7), linking each video to its
  case and export bundle.

## Milestone 6: case-file export

- **The style guide's zod schema is the contract.** `npm run schema` there generates a JSON
  Schema (input shape); casefile vendors it, validates every `case.json` with `jsonschema`
  before writing, and a test compares the vendored copy with the sibling repo's.
  `npm run validate-case` re-checks a bundle with zod itself plus cross-references.
- **Clock.** casefile keeps ref-relative sync (`t_asset = t_ref + offset_s`); the export turns
  it into the case file's `offset` (incident time of the source's t=0) = r0 − offset_s, where
  r0 is the reference's incident position from an anchor ("t in file X is t0") or its
  recorded_at. The sign conventions are unit-tested against media/sync.py. Unsynced footage
  falls back to its own clock with a warning.
- **Mutes are applied, not described.** Confirmed profanity and PII flags (padded windows)
  become silence in the mezzanine, with a 20 ms fade *outside* the window, gain evaluated
  every 64 samples. Measured on the Brownsville angle: the 8 windows went from −32…−43 dBFS
  to −83…−121 dBFS; neighbouring audio unchanged to 0.1 dB. The same windows go to
  `mutes[]` (new in the schema, style-guide D20) for MuteIndicator.
- **Captions.** Words are found by their *unpadded* detector hit (`payload.raw`), so the
  padding does not swallow short neighbours ("the fuck" stays "the ▮▮▮▮"). Profanity stays in
  the text with a muted range; PII is replaced by `[name]`/`[address]`/… so it never reaches
  the case file. A confirmed PII region that hits no transcribed word blocks the export (the
  caption could not be scrubbed).
- **Names never leave.** People export as `p<id>` with label and on-screen role; real names
  of anyone not publicly charged are searched for in every label, badge and timeline entry
  (blocker) and in captions (warning: detection already ran in M4, a hit means a human
  rejected it or detection missed it). Age only for charged people. Manifest has no file
  names (bodycam file names can carry officer names).
- **Stale media is never left behind.** Mezzanines are cached by (source hash, recipe, mute
  set). With `--no-media` / the web button, only cached matches are placed; a file whose mutes
  changed is removed and listed in `media_missing`.
- **Agency on screen** is a case field, defaulting to the agency of the case's requests:
  footage from public releases has no request.
- **Web button writes case.json only**; encoding (4 min for 10 min of 1080p60 on this Mac)
  stays in the CLI so a request never blocks for minutes.
- **Not in M6:** charges, outcome, CAD log, route and annotations are not modelled yet (a
  warning on every export); faces/plates need a human sign-off per video until M8.

## Milestone 7: cut list, narration, render

- **The cut list lives in casefile** (`cut_shot`), the edit in Remotion. casefile emits
  `edit.json` (schema vendored from `../style-guide/fixtures/edit.schema.json`, drift-tested);
  the style guide's `Episode` composition plans and renders it. In/out are stored in the
  active file's own time and converted to the incident clock at export, so a later re-sync
  moves shots with their footage instead of leaving them on stale times.
- **Draft semantics.** `script_draft.is_draft` stays true until a human approves. Approval is
  recorded (`approved_by/at`; DB check). Any text change resets it and drops the TTS take,
  since the old audio no longer matches. LLM narration needs ≥1 citation to be approved and
  blocks the export without one. Real names in narration or advisory are blockers, like labels.
- **LLM suggestions see the export's view, not the DB.** Captions are already scrubbed and
  speakers are role labels, so names never reach OpenRouter. Citations are indices into
  the lines shown; out-of-range or empty citation lists are refused rather than stored.
- **ElevenLabs is click-only.** No batch "voice everything". Cached by sha256 of
  (text, voice, model, format); the hit is reported so it is visible that nothing was billed.
  Tests use a fake synth and `httpx.MockTransport`; no key is ever needed for the suite.
- **Final renders refuse drafts and unvoiced narration** (both in `casefile render --final`
  and in the composition itself, so a direct Remotion render cannot bypass it).
- **Render staging uses hard links** into the Remotion project's gitignored `public/bundles/`.
  Remotion's `bundle()` copies all of `public/` into a temp dir per run and never deletes it
  (it filled the disk during testing: 41 copies, 4 GB); `render-episode.mjs` now removes it on exit.
- `fmt_ts` moved to `casefile/timefmt.py`: `production.edit` importing `cli.common` created
  an import cycle that only showed outside pytest. A test now imports the modules fresh.
- Live run (scratch, CBP Brownsville): 4-shot, 37 s cut rendered in ~50 s; footage audio
  −39 to −41 dB, cards silent, the confirmed language mute at A-3 127.9 s measured −91 dB in
  the episode. Axon files have no audio in their pre-event buffer (A-2 20–80 s, A-3 first
  ~100 s); that is in the originals, not a pipeline fault.

## Milestone 8: face and plate redaction

- **Burned into the mezzanine, not drawn in Remotion** (user's choice, 2026-12-08). The bundle
  never contains an unblurred face, every layout works (split/pip/grid), and nothing in
  Remotion can switch it off. casefile leaves `case.json` `redactions[]` empty; the style
  guide's Redaction component stays for samples. Files with nothing to blur keep their M6
  cache keys.
- **Policy: blur civilians, officers stay visible** (user's choice). The detector cannot tell
  who is who, so the reviewer decides per track: blur / keep (officer, agency vehicle) / false.
- **Models** (downloads approved 2026-12-08), pinned by sha256, run locally with onnxruntime:
  YuNet 2023mar (faces, MIT, 233 kB; CoreML) and YOLOv9-t 640 plates end-to-end
  (ankandrew/open-image-models, MIT, 7.8 MB; CPU, because CoreML rejects the graph's
  empty-result shapes). Run directly rather than through OpenCV 5's DNN module, which is
  mid-rewrite. YuNet is fixed at 640×640, so 1080p frames are scanned whole and as 640 px
  tiles at full resolution, merged by NMS; plates whole + four 60 % tiles.
- **Tracks, not detections, are the review unit.** Greedy IoU tracker with a centre-distance
  fallback (bodycam swings), gap limit 1 s (faces) / 2 s (plates), drop tracks with < 3 hits
  unless one detection is strong. Boxes are smoothed, padded (faces 30 %, plates 20 %,
  min 28 px) and held 0.3 s + one sample past each end.
- **Pending blocks the export; so does a stale sign-off.** The sign-off stores a digest of
  the tracks and the scan; it is "I watched the whole file with every box shown". Drawn boxes
  count as a decision (blur) already. A re-scan refuses to discard decisions without
  `--replace`; drawn tracks always survive it.
- **The blur is destructive**: downsample to 1/16, upsample, Gaussian. A Gaussian alone can
  sometimes be partly inverted. Faces: feathered ellipse with a fully covered core.
- Live run (scratch, CBP Brownsville; CBP had already blurred most faces in this release):
  A-2 (91 s) scanned in 65 s → 6 face tracks (1 clear face, 2 likely people behind glass,
  3 false) and 3 "plates" that were all the burned-in Axon timestamp. One person in a car
  window was missed and drawn by hand. Expect misses on dark footage: the human pass is the
  safety net, not the detector.
- **Fragments are merged.** At 3 fps with a swinging camera one plate came out as ~50 short
  tracks. A second pass joins tracks of the same kind that reappear near where they ended
  (plates: within 8 s and 0.2 of the frame; faces: 3 s / 0.06); near-identical small boxes
  from neighbouring tiles count as duplicates. A-3: 77 → 33 plate tracks. Bridging a gap
  over-covers, the safe direction. Faces barely merge: in dark footage most face hits are
  noise, and loose merging just smears them over the file.
- **Raw detections are kept** (`media/redact/<asset>/detections.json.gz`), so
  `casefile redact retrack` re-tunes tracking in ~15 s instead of a 7-minute re-scan.
- **Burn-in speed.** First version: 18 min 45 s for 10.7 min of footage. The cause was one
  near-full-frame "face" box blurred with a full-resolution Gaussian of sigma size/8 (~2 s per
  frame). Smoothing now happens at the 1/16 size with a capped full-size pass, frames go
  through the pipes as yuv420p (no BGR round trip), and untouched frames are passed without
  a copy: 4 min 50 s for both files, the same as a plain encode. Recipe `redact-v2`.
- `casefile export prune [--delete]` removes cached mezzanines no case uses any more: each
  change of mutes, blur or recipe leaves the previous encode behind (1.2 GB on the scratch
  case alone).
- Scan speed: ~0.75–0.8x real time (A-3, 9:12, in 7:30) on the M4; faces dominate (9
  YuNet passes per frame at 10 fps).
- Known gaps: no automatic follow of a drawn box (keyframes by hand; an OpenCV tracker would
  help); burned-in camera overlays produce false plate tracks; detection is CLI-only (minutes
  per file); agency-burned subtitles (CBP's include the profanity we mute) need a drawn
  "other" box.

## Milestone 9: YouTube sync and ROI

- **Read-only, no upload** (your call): scopes are `youtube.readonly`,
  `yt-analytics.readonly` and `yt-analytics-monetary.readonly`. Publishing stays a human act
  in Studio; casefile only links a video to its case(s), and optionally to the export bundle
  it was cut from (the manifest sha256 is stored, and the bundle's case must match).
- **No BigQuery** (your call): Postgres only. `youtube roi --csv` covers spreadsheets; a
  BigQuery load can come later.
- **Two sources of views.** Lifetime `viewCount` (Data API) is real time and is what ROI
  uses. Daily rows (Analytics API, `video_metric`) give watch time, revenue and a "first 28
  days" figure, which compares old and new videos fairly. A video younger than the window plus
  3 days of lag has no window figure yet.
- **Re-fetch window.** Analytics are revised after the fact (revenue for weeks), so each sync
  upserts the last 35 days. `--full` re-fetches since publication.
- **Revenue fallback.** If monetary metrics are refused (not monetized, or no access), the
  sync retries without them, notes why on the video, and never overwrites revenue already
  stored with nothing.
- **Other channels' videos** get details and lifetime counters only. The Analytics API
  serves only the authorized channel.
- **One OAuth helper** (`casefile.google_auth`) for Gmail and YouTube: one token file per API,
  and a token whose scopes changed is discarded rather than used.
- **ROI definitions** (also in `publish/roi.py`):
  - A video about N cases gives each case 1/N of its numbers.
  - A case's views are split evenly between the agencies whose fulfilled requests supplied
    footage. Public-release footage with no request goes in its own row.
  - Fees are everything paid, including on cases never published and on denied requests.
    Dead ends are part of an agency's real price.
  - A case's wait is the longest submitted → fulfilled time of its fulfilled requests: the
    case could not be produced before the last records arrived.
  - An agency's views per day waited divides its credited views by the summed waits of the
    requests that fed published cases. The report also shows the median wait over all its
    fulfilled requests.
  - Free footage has no views per $: the report shows "-", not infinity.
- Computed in Python from a few queries, not SQL views. At this scale (hundreds of cases)
  that is instant, and the definitions stay testable and in one place.
