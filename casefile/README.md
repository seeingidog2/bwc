# casefile

Records-request and production pipeline for bodycam case reconstructions. See `DECISIONS.md`.

```sh
cp .env.example .env
docker compose up -d --wait
uv sync
uv run alembic upgrade head
uv run casefile db seed        # Florida agencies (portal URLs are TODO, fill by hand)
uv run pytest
```

Set `CASEFILE_REPLY_TO` in `.env` (a dedicated mailbox) before drafting; drafts are refused
without it.

```sh
casefile case add --title "Pursuit ends in canal" --date 2026-11-02 --time 21:40 \
  --location "N Dale Mabry Hwy & W Columbus Dr, Tampa" --person "John Example:subject"
casefile request draft 2026-11-02-pursuit-ends-in-canal tampa
casefile request approve R-1          # interactive only
casefile request show R-1 --body | pbcopy   # submit by hand, then:
casefile request mark-submitted R-1 --portal-ref P26-0042
casefile request log-event R-1 --status fee_quoted --fee-quoted 37.50 --due +14d
casefile request due
casefile agency stats --active
```

## Email ingestion (milestone 3)

1. Put `OPENROUTER_API_KEY=...` in `.env`.
2. Gmail (optional; `inbox import` works on `.eml` files without it):
   - In a GCP project you control: enable the Gmail API, create an OAuth client of type
     *Desktop app*, download the JSON to `.secrets/gmail_client.json`.
   - In Gmail, create a label `casefile` and a filter that applies it to agency replies.
   - `casefile inbox auth` (browser, once; read-only scope).

```sh
casefile inbox pull                # or: casefile inbox import ~/Downloads/*.eml
casefile inbox list                # review queue
casefile inbox show 12
casefile inbox accept 12 --request R-3 --status fee_quoted --fee 84 --due 2026-12-22
casefile inbox ignore 13 --reason newsletter
```

## Footage pre-production (milestone 4)

Needs `ffmpeg` on PATH (`brew install ffmpeg`). Everything runs locally: Whisper and spaCy
download their models once on first use. Speaker labels are optional:
`uv sync --extra diarize`, accept the terms of `pyannote/speaker-diarization-community-1` on
huggingface.co, and put `HF_TOKEN=...` in `.env`. Speaker labels run on the Apple GPU
(about 20× realtime); a full 9-minute bodycam angle takes about 3.5 minutes end to end. If
labels can't run (extra missing, terms not accepted), transcription carries on without them.

```sh
casefile asset add CASE ~/Downloads/Axon_Body_3_*.mp4              # hash, store, WAV + proxy
casefile asset add CASE dashcam.mp4 --kind dashcam --request R-3
casefile asset add CASE incident_report.pdf --kind report
casefile asset edit A-1 --device X60123456 --recorded-at 2026-11-02T22:14   # from the hints
casefile asset prep CASE            # transcribe → suggest flags → sync angles
casefile asset transcript A-1 [--srt]
casefile flag list --case CASE                 # review queue (suggested)
casefile flag confirm F-3 F-4                  # or: --asset A-1 --kind profanity
casefile flag reject F-5 --note "business address, public"
casefile flag add A-1 --kind pii_name --start 1:02.5 --end 1:03.4   # a miss
casefile asset sync CASE --ref A-1             # offsets: t_asset = t_ref + offset
```

Files are stored content-addressed and read-only under `data/media/` (gitignored).
`asset fetch CASE https://…` downloads a direct file link; share *pages* (Evidence.com,
portals) are refused by design: download those in a browser.

## Web UI (milestone 5)

```sh
casefile web                 # http://127.0.0.1:8765/?token=...  (open the printed link)
casefile web --port 8770 --open
```

- **Cases**: Kanban by case status (move a card with its dropdown); request counts, files,
  flags waiting for review.
- **Requests**: Kanban by stage (drafted → approved → with the agency → closed); overdue
  follow-ups are marked.
- **Request page**: append-only timeline, the request text, approve (type the id, as in the
  CLI), the submit-it-yourself checklist and "mark submitted", and "log what happened".
- **Review** (per file): the player jumps to each flag; `j`/`k` move, `c`/`x` confirm/reject,
  `i`/`o` + "add flag" for a region the detectors missed. "Preview mutes" silences flagged
  regions while playing so you hear the result.

It listens on 127.0.0.1 only and needs the token in the printed link; see DECISIONS.md.

## Production hand-off (milestone 6)

Editing happens in Remotion (`../style-guide`). casefile hands it a bundle:

```sh
casefile export check CASE            # checklist: blockers and warnings, writes nothing
casefile export run CASE              # → data/exports/CASE/ (case.json, media/, manifest.json)
casefile export run CASE --no-media   # case.json only; reuses media already encoded
```

- **case.json** follows the style guide's CaseFile schema (vendored as
  `src/casefile/export/casefile.schema.json`; a test fails if it drifts from
  `../style-guide/fixtures/casefile.schema.json`). Times are seconds on the incident clock.
- **media/** holds one mezzanine per source: H.264 at 30 fps, up to 1080p, AAC 48 kHz,
  t=0 = the file's t=0, with every **confirmed** mute already silenced (20 ms fade outside
  the window). Encoded once per (file, set of mutes) and cached.
- **manifest.json** records hashes, offsets and how they were derived, flag ids that went in,
  and the speaker map. It carries no file names or real names.

Fill in what the export needs on the case's **Production hand-off** page in the web UI:
incident clock (timezone, t0, optional anchor "this moment in this file is t0"), location and
agency on screen, on-screen label and role for each person, wearer of each file, speaker →
person mapping, timeline beats, and a per-file "nothing needs blurring" sign-off (until M8
adds face/plate tracking). Blockers: unreviewed flags, unmapped speakers, missing labels, a
real name of anyone not publicly charged in a label, badge or timeline entry, unsigned
video, or footage that cannot be placed on the clock.

Check a bundle with the real zod schema: `cd ../style-guide && npm run validate-case -- PATH/case.json`.

## Cut list, narration and render (milestone 7)

The episode is cut in casefile's web UI and rendered by Remotion:

- **Cut page** (`/cases/CASE/cut`, linked from Production): pick a file, scrub, press
  <kbd>i</kbd>/<kbd>o</kbd> to mark in/out (times in that file), add the shot. Shots are
  footage (single, split, pip or grid; the *active* file carries the sound) or cards
  (advisory, case file, outcome). Reorder, edit, preview each shot. Advisory items are set on
  the Production page.
- **Narration** sits on a shot at an offset. Write it, or press *Suggest a cited draft*: the
  LLM sees only the shot's scrubbed captions (role labels, `[name]` placeholders) and timeline
  beats, must cite the numbered lines it uses, and uncited answers are refused. Every block
  starts as a **draft**; *Approve* records who checked it. LLM text cannot be approved without
  source links. Editing the text makes it a draft again and drops its voice take.
- **Voice** (ElevenLabs, paid; button only): `ELEVENLABS_API_KEY` and
  `CASEFILE_ELEVENLABS_VOICE_ID` in `.env`. Takes are cached by (text, voice, model, format),
  so pressing it again never bills twice.

```sh
casefile render CASE                 # draft MP4 → data/renders/CASE/CASE-<time>-draft.mp4 (+ .json record)
casefile render CASE --stills=0,300  # PNGs of chosen frames
casefile render CASE --check         # export + plan only
casefile render CASE --final         # refuses draft or unvoiced narration
```

`render` exports (as in M6, now with `edit.json` and `narration/*.mp3`), hard-links the
bundle into `../style-guide/public/bundles/CASE/` (`CASEFILE_REMOTION_DIR` to change) and
runs `scripts/render-episode.mjs`. Draft renders carry a "Draft narration · not for
publication" mark; unvoiced narration shows as captions only.

## Face and plate redaction (milestone 8)

Every video file is scanned, reviewed by a human, and the blur is burned into the footage
casefile hands to Remotion (the bundle never holds an unblurred face).

```sh
casefile redact models --fetch   # once: two pinned ONNX models (8 MB, MIT) → data/models/
casefile redact detect A-ID      # local scan: faces at 10 fps, plates at 3 fps (~0.7× real time)
casefile redact list A-ID        # tracks and what still blocks the export
casefile redact retrack A-ID     # rebuild tracks from the saved scan (after tuning)
casefile export prune --delete   # drop cached encodes no case uses any more
```

Then review on the file's **Redaction** page (from Production, or the file's review page):

- Every track is drawn over the video (dashed = undecided). Decide each one: **Blur**,
  **Visible (officer)** / **Leave visible**, or **False**. Keys: <kbd>j</kbd>/<kbd>k</kbd> next/previous
  track, <kbd>b</kbd>/<kbd>v</kbd>/<kbd>x</kbd>/<kbd>u</kbd> decide. "Preview blur" shows the result.
- The detector misses faces (dark footage, profiles, people behind glass). Press
  <kbd>d</kbd> and drag a box on the paused frame; select a drawn track and draw again later
  in the file to add keyframes (boxes are interpolated between them).
- Watch the whole file with the boxes shown and **sign off**. Any later change (a decision,
  a box, a re-scan) makes the sign-off stale and blocks the export again.

Policy: civilians' faces and plates are blurred, on-duty officers stay visible. The blur
shrinks each region to 1/16 before blurring, so it cannot be undone. `casefile export run`
re-encodes only files whose blur or mutes changed.

## YouTube stats and ROI (milestone 9)

Read-only. You upload in YouTube Studio; casefile never uploads, edits or deletes anything.

One-time setup, in the same GCP project as the Gmail client:

1. Enable **YouTube Data API v3** and **YouTube Analytics API**.
2. Reuse the Desktop OAuth client (`.secrets/gmail_client.json`), or point
   `CASEFILE_YOUTUBE_CLIENT_SECRETS` at another one.
3. On the OAuth consent screen, set the publishing status to **In production**. In "Testing",
   Google expires refresh tokens after 7 days. The app stays unverified, so the consent screen
   shows a warning that only you will see.
4. `casefile youtube auth`: pick the channel's account (or brand account). The token is saved
   at `.secrets/youtube_token.json` (mode 0600).

```
casefile youtube link https://youtu.be/ID CASE [CASE...] [--bundle exports/CASE]
casefile youtube sync            # details, lifetime counters, daily analytics
casefile youtube list
casefile youtube roi [--csv DIR] # per agency, per case type, per case
casefile youtube unlink ID [CASE]
```

The web UI has the same features on two pages: **Videos** (link, sync, unlink) and **ROI**.
Each case page lists its published videos.

Daily analytics run 2–3 days behind, and YouTube revises them for weeks, so each sync
re-fetches the last 35 days (`CASEFILE_YOUTUBE_REFETCH_DAYS`). Revenue appears only for a
monetized channel. Without it, sync notes the gap and the revenue columns stay empty.
