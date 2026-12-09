# Phase 1 runbook: first real cases, from request to published video

This runbook is for the person operating casefile. It lists everything to do, in order, to
take two or three real cases from records request to published video. Every step names who
does it:

- **You**: a judgment, an outside account, or something legally yours (approving,
  submitting, paying, deciding what is blurred or muted, publishing). Done in the casefile
  UI, in a browser, or in your own terminal.
- **Agent**: the Claude Code terminal runs the CLI: drafting, ingesting, long jobs,
  reports, bookkeeping.
- **You → Agent**: you decide or supply the facts; the agent types the command.

Commands are written `casefile …`; run them as `uv run casefile …` from `casefile/`.

## The workspace

| Pane | What runs there |
|---|---|
| Browser: casefile UI | Boards, request timelines, flag review, Redaction, Production, Cut, Videos, ROI |
| Terminal tab 1 (yours) | `casefile web`, left running. `request approve` and other commands that need you at the keyboard |
| Terminal tab 2: Claude Code | The agent operating the CLI |

- [ ] **You:** start the UI yourself in tab 1: `uv run casefile web`. Open the printed
      link; it contains a one-time token. Keep the server out of the agent's terminal so it
      survives agent restarts.
- [ ] The UI and the CLI share one database. After the agent runs something, **reload the
      page** to see it.
- [ ] Long jobs (`asset prep`, `redact detect`, `export run`, `render`) take minutes. Ask
      the agent to run them in the background and tell you when they finish; review
      something else meanwhile.

**Rules for the agent.** These are written into `casefile/CLAUDE.md`, so the agent loads
them automatically.

- It never approves requests, submits to agencies, pays, confirms or rejects flags, decides
  redaction tracks, signs off, approves narration, or uploads to YouTube. Request approval
  is also blocked in code: it refuses anything but an interactive terminal.
- It records what *you* tell it happened. It never invents a date, fee or status, and it
  asks when something is unclear.
- Everything it writes is labelled `<your user> via claude`, so the audit trail shows who
  typed what.
- It never opens `.env` or `.secrets/`, and never prints keys or tokens.
- It confirms before anything that deletes data (`export prune --delete`, `youtube unlink`).

**Ground rules that the tool enforces and you must not work around**
- casefile never sends anything. You approve every request, submit it yourself and record
  that you did.
- Every flag, blur and narration line is a suggestion until you decide it.
- Secrets live only in `.env` and `.secrets/`. Never paste them into chat, tickets or commits.

**What "done" looks like for this phase**
- [ ] 2–3 cases requested from 2+ agencies, with every agency reply recorded
- [ ] At least one case fulfilled, produced, redacted, rendered with `--final`, uploaded and
      linked
- [ ] `casefile youtube roi` shows that case with real fees, wait and views
- [ ] A friction log (section 11)

---

## 0. Before anything else

- [ ] **You:** free disk space. About 7 GB is free. One 10-minute bodycam file plus its
      proxy, mezzanine and render uses 2–3 GB. Aim for at least 100 GB, or tell the agent
      which larger drive to set `CASEFILE_DATA_DIR` to before you ingest anything.
- [ ] **You → Agent:** commit the code. Nothing is committed yet; have the agent commit
      before real data goes in, so you have a known-good version to return to.
- [ ] **Agent:** set up a nightly database dump outside the repo. Real request history is
      the legal paper trail. Example:
      `docker exec casefile-postgres-1 pg_dump -U casefile casefile | gzip > ~/casefile-backups/casefile-$(date +%F).sql.gz`
- [ ] **Agent:** `docker compose up -d` (start Docker Desktop first), then
      `uv run alembic upgrade head`. The database should be at revision `0008`.
- [ ] **You:** check that the UI header says `db casefile`. Phase 1 uses the main database;
      `casefile_scratch` stays for experiments.

## 1. One-time setup: identity and secrets (`.env`)

Edit `.env` yourself; the agent does not open it.

- [ ] **You:** `CASEFILE_OPERATOR_NAME=<your name>`: recorded on everything you approve,
      decide or sign off in the UI and in your own terminal.
- [ ] **You:** `CASEFILE_REPLY_TO=`: the real mailbox agencies should reply to. It is
      currently the placeholder `records@example.invalid`, which goes into every request.
      Use a dedicated address for the channel.
- [ ] **You:** `CASEFILE_REQUESTER_NAME=`: optional. Florida accepts anonymous requests.
- [ ] Already set: `OPENROUTER_API_KEY` (email classifier, narration suggestions) and
      `HF_TOKEN` (speaker diarization).
- [ ] **You:** `ELEVENLABS_API_KEY` and `CASEFILE_ELEVENLABS_VOICE_ID`. Pick the voice in
      your ElevenLabs library. This is paid; each line is cached, so you pay for it once.
- [ ] Optional: `CASEFILE_FOLLOW_UP_DAYS` (default 10) and
      `CASEFILE_FEE_ESTIMATE_THRESHOLD` (default $25: requests ask for an estimate above
      this amount).

## 2. One-time setup: Google (Gmail + YouTube), about 15 minutes

All of these are free and read-only. Use one GCP project for both.

- [ ] **You:** in the GCP console, enable **Gmail API**, **YouTube Data API v3** and
      **YouTube Analytics API**.
- [ ] **You:** create an OAuth client of type **Desktop app**. Save its JSON as
      `.secrets/gmail_client.json`; YouTube uses the same file.
- [ ] **You:** set the OAuth consent screen's publishing status to **In production**. In
      "Testing", the login expires after 7 days. Expect an "unverified app" warning; only
      you see it.
- [ ] **You:** in the records mailbox, create the label `casefile`. Add a filter that applies
      it to agency mail (govqa.us, nextrequest.com, justfoia.com, and each agency's
      address as you learn it).
- [ ] **You (tab 1):** `casefile inbox auth`. A browser opens; sign in as the records mailbox.
- [ ] **You (tab 1):** `casefile youtube auth`. Sign in as the channel's account (or brand
      account).
- [ ] **Agent:** check both: `casefile inbox pull --dry-run` lists labelled mail, and
      `casefile youtube sync` says "synced 0 videos".

## 3. Agencies

All 11 seeded Florida agencies still have `portal_url = TODO` and no records email.

- [ ] **You:** pick the agencies for your first cases (2–3 is plenty).
- [ ] **You:** find each agency's public records page yourself (the official site, not a
      third-party directory).
- [ ] **You → Agent:** give the agent the URL, portal type, email and fee notes; it runs
      `casefile agency edit "<agency>" --portal-url … --portal-type … --email … --fee-notes "…"`.
- [ ] **You:** keep the default rate limits for phase 1: 3 open requests and 5 new requests
      per week per agency. Only you can override a limit; the override needs your terminal.
- [ ] Texas agencies need the date, approximate time, specific location and at least one
      named person in the recording. Drafting refuses without them.

## 4. Choose and enter the first cases

Good first cases are in Florida, 1–6 months old, with charges filed or the case closed.
Active investigations get denied under §119.071(2)(c).

- [ ] **You:** choose the cases and collect the facts: title, date and time, location,
      report number, news links, people and their roles.
- [ ] **You → Agent:** the agent runs `casefile case add …`,
      `casefile case add-person CASE "Name" --role …` and
      `casefile case edit CASE --disposition …`.
      Victims and witnesses are never named in requests.
- [ ] **You:** check each case page in the UI.

## 5. Requests: draft → approve → submit by hand

- [ ] **Agent:** `casefile request draft CASE "<agency>"` (all five record kinds by default).
      It shows you the draft with `request show R-N`.
- [ ] **You:** read the draft in the UI (Requests → R-N). Ask for changes; the agent runs
      `request edit` or `request rerender`.
- [ ] **You (tab 1):** `casefile request approve R-N`. You type the request id to confirm;
      the agent cannot do this step.
- [ ] **You:** submit through the portal or by email, following the checklist on the request
      page. Keep the confirmation.
- [ ] **You → Agent:** tell the agent "submitted R-N via portal, tracking number X". It runs
      `casefile request mark-submitted R-N --via portal --portal-ref X`. The tracking
      number is how agency emails get matched to the request.

## 6. Daily: agency replies, fees, follow-ups (about 10 minutes a day)

- [ ] **Agent:** `casefile inbox pull`. It reports what was applied automatically and what is
      queued.
- [ ] **You:** decide each queued email: the agent shows it with `inbox show N`, and you say
      accept (with any corrections) or ignore. The agent runs `inbox accept` or
      `inbox ignore` only on your word, item by item.
- [ ] **You → Agent:** anything outside email (portal messages, phone calls): tell the agent
      what happened; it runs `request log-event R-N --status … --note … --follow-up +7d`.
- [ ] **You:** pay fees yourself; neither casefile nor the agent ever pays. Then tell the
      agent the exact amounts: `--status fee_quoted --fee-quoted 42.50 --due <date>`, then
      `--status paid --fee-paid 42.50`. ROI runs on these numbers.
- [ ] **You:** decide whether to appeal denials. The agent records the basis with
      `--status denied --denial-basis "119.071(2)(c)"`.
- [ ] **Agent:** `casefile request due`. It gives you the day's follow-ups and deadlines.
- [ ] **Agent, weekly:** `casefile agency stats`.

## 7. Footage in

- [ ] **You:** download from the agency's share link (usually Axon Evidence.com) in your
      browser. Signing in is yours; the agent never handles your logins. Put the files in
      one folder and tell the agent where.
- [ ] **Agent:** `casefile asset add CASE <files…> --kind … --request R-N --device … --recorded-at …`
      (use `--move` on a full disk). For a plain https file link, `asset fetch` instead.
- [ ] **You → Agent:** tell the agent what arrived and what didn't. It runs
      `request log-event R-N --status fulfilled|partially_fulfilled --item bwc=received …`.
      The fulfilment date drives "views per day waited".
- [ ] **Agent, background:** `casefile asset prep CASE`: proxies, transcripts, flag
      suggestions and angle sync (roughly real time per file). It reports the hints from
      `asset show`.

## 8. Review: flags (audio) and redaction (video)

All decisions here are yours, made in the UI.

- [ ] **You:** flags. Open the case, then each file's review page. The player jumps to each
      flag. Confirm it (it will be muted) or reject it; add anything missed.
- [ ] **Agent, background:** `casefile redact detect A-N` for each video file (about 0.8×
      real time, all local).
- [ ] **You:** open each file's **Redaction** page and decide every track:
      **Blur** (civilians), **Visible** (officers), **False** (not a face or plate; the
      Axon timestamp overlay is often detected as a plate).
- [ ] **You:** watch the **whole** file with the boxes shown. Press `d` and drag to box
      anything missed: people in dark car windows, screens, documents, and burned-in
      subtitles that show muted words.
- [ ] **You:** sign off on the Redaction page. Any later change cancels the sign-off and
      blocks the export again.

## 9. Production → export → cut → render

- [ ] **You:** **Production page**: incident time and timezone, roles shown on screen (never
      real names unless charged), speaker → person mapping, who wore each camera, timeline
      events, content advisory.
- [ ] **Agent:** `casefile export check CASE`. It lists the blockers; you fix the ones that
      need a decision.
- [ ] **Agent, background:** `casefile export run CASE`. Burns in the blur and mutes
      (several minutes per 10 minutes of footage).
- [ ] **You:** **Cut page**: shots, cards, order. "Suggest" drafts narration with citations.
      **Check every claim against its source**, edit it, approve it, then voice it
      (ElevenLabs, paid, cached).
- [ ] **Agent, background:** `casefile render CASE --check`, then a draft render
      (`casefile render CASE`). It tells you where the file is.
- [ ] **You:** watch the draft end to end. Draft narration is watermarked.
- [ ] **Agent:** `casefile render CASE --final --out data/exports/<slug>.mp4`. This refuses
      to run while any narration is a draft or unvoiced.

## 10. Publish and link

- [ ] **You:** upload in **YouTube Studio**: title, description (cite the agency and the
      request), age restriction if needed, and the "altered or synthetic content"
      disclosure for the AI voice if it applies.
- [ ] **You → Agent:** give the agent the video URL. It runs
      `casefile youtube link <URL> CASE --bundle data/exports/<slug>` and
      `casefile case edit CASE --status published`.
- [ ] **Agent, daily or weekly:** `casefile youtube sync`. The first useful numbers come
      after about a week.
- [ ] **You:** after 28 days, read the **ROI** page (the agent can export it with
      `casefile youtube roi --csv reports/`).

## 11. Keep a friction log

Write down, with dates, every time you:
- had to work around the tool, or used SQL or a spreadsheet instead
- were surprised by an inbox classification, a flag or a redaction track
- waited on something slow (note the file length and the time)
- had to correct the agent, or it did something you didn't ask for
- **found a missed face, plate, name or swear word in a render. This is the most important
  item.**

## Known limitations going in

- No portal automation: you submit and copy portal messages by hand (by design in v1).
- Redaction misses faces in dark footage, and drawn boxes don't follow movement. Your full
  watch-through before sign-off is the safety net.
- In code, only request approval and rate-limit overrides are blocked for the agent. Flag,
  inbox, redaction and sign-off commands follow the agent's rules (`CLAUDE.md`), not a hard
  lock. Note in the friction log if that ever matters.
- ROI is only as good as the fees and dates recorded. A missing `fee_paid` counts as free.

## A normal week

| When | You | Agent |
|---|---|---|
| Daily | Decide queued email, follow up with agencies, pay fees | `inbox pull`, `request due`, record what you report |
| On footage | Download, review flags, redaction, sign-off | `asset add`, `asset prep`, `redact detect` |
| Per episode | Production page, cut and narration, watch the draft, upload | `export run`, renders, `youtube link` |
| Weekly | Read ROI and the friction log | `youtube sync`, `agency stats`, check backups, `export prune` (after asking) |
