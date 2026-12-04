---
name: "simas-inbox"
description: "Simas's own messaging app 'Inbox' (repo Simanauskas/inbox, inbox.simas.fit, TestFlight iPhone app, Matrix server matrix.simas.fit on his VPS 'sky'): one thread per person across WhatsApp, Telegram, Messenger, Instagram, iMessage and SMS via Synapse, mautrix bridges, BlueBubbles and Sygnal push, plus Claude reply suggestions, voice-note transcripts, dictation and the the Donna assistant front end. Use whenever he mentions Inbox, sky, merging chats, which app a reply goes out on, bridge logins, missing chats or history, the Facebook import, BlueBubbles, notifications, the badge or the red number on Settings, TestFlight, reply suggestions, dictation or his word list, Donna’s voice mode or the Action Button (details: donna skill), reels, polls, groups, Lists, docker compose, the MacBook Air, or messages not arriving, a person shown twice, unread counts — even without saying 'Inbox'. Not for iCloud mail (icloud-mail-rules), the training dashboard (simas-fit-update) or RAI Academy."
---

# Inbox — one thread per person across all his messaging apps

Built from 21 Nov 2026. One ad-free app for WhatsApp, Telegram, Messenger, Instagram, iMessage and
SMS. Each **person** is one thread with all their history; new messages go to their **default app**,
replies go back on **the app they last wrote from**. Self-hosted instead of Beeper; Viber dropped (no
workable bridge).

**His standing wish (26 Nov): give him everything the apps can do without being asked feature by
feature.** When a bridge offers something (`com.beeper.room_features`), build it.

## Where things are

| Thing | Where |
|---|---|
| Repo | **`Simanauskas/inbox`** (private). Pushing `main` deploys the web app (Cloudflare Pages) and, for changes under `app/`, builds a TestFlight version |
| Web app (React 18 + Vite, PWA, also in his Mac Dock) | `app/` → Pages root dir `app`, env `VITE_HOMESERVER=https://matrix.simas.fit`, domain `inbox.simas.fit` |
| iPhone app (Capacitor 8 shell) | `app/ios`, `app/capacitor.config.json`, `.github/workflows/ios.yml` |
| Server (Docker compose) | `server/` in the repo; **runs straight from the repo** at `/root/projects/inbox/server` on sky (data/, .env, imports/, backups/ there, not in git) |
| Tests | `app/src/*.test.js` (`npm test`), `dev/` (local Synapse + mock bridge) |
| His account | **`@s:matrix.simas.fit`** |
| Public address | Cloudflare Tunnel **`inbox`**: `matrix.simas.fit` → `http://synapse:8008` |

- **sky** = his VPS (Hostika.lt VX4, Lithuania, 8 vCPU, 16 GB RAM, 148 GB, Ubuntu 24.04), IP 38.210.227.214
  since 3 Dec 2026 (the old one, 38.210.227.208, is **old-sky**: stopped, never start it). Every project is in
  `/root/projects/<name>` (map: `/root/projects/README.md`); Inbox runs from `/root/projects/inbox/server`. SSH key-only; he uses `ssh inbox` from his **main
  Mac**. Claude Code sessions usually run **on sky itself** as root (`/root/projects/inbox` = the repo, signed in
  to GitHub with repo + workflow scopes). Commands he runs from his Mac must be written as
  `ssh inbox '…'` (and `/root/.local/bin/claude`, which isn't on a plain ssh PATH).
- **MacBook Air** (2013, Big Sur, Messages on his Apple ID) runs only **BlueBubbles Server 1.9.12**
  (Private API off) + the `inbox-mac` tunnel (`bb.simas.fit`, WAF lets only sky in). Must stay awake.
  He doesn't want anything else installed there. SMS arrive via the iPhone's Text Message Forwarding
  to the Air (on since 24 Nov). BlueBubbles' API is behind Cloudflare: send a `curl/8.x` User-Agent.
- Nightly `backup.sh` 04:17 → `/root/projects/inbox/server/backups`.

## Architecture

```
web / iPhone app ──HTTPS──▶ Synapse ◀─▶ mautrix bridges ─▶ WhatsApp / Telegram / Messenger / Instagram
                               │     ◀─▶ mautrix-imessage ─▶ BlueBubbles on the Air ─▶ iMessage + SMS
                               ├─▶ Sygnal ─▶ web push (Mac, browsers) + APNs (iPhone app)
                               └── services as @s: suggest (+ollama in /root/projects/local-ai), transcribe (Whisper: voice notes + dictation),
                                   readsync, contacts, people, reels, health, fbimport (one-off import)
Donna (assistant; own skill **donna**) = separate service /root/projects/donna → https://assistant.simas.fit (not in this repo)
```

- **No backend of its own for chat**: the app is a thin Matrix client (`app/src/matrix.js`); rooms are
  unencrypted (own server). Rooms/account data/sync token cached in IndexedDB. Federation and
  registration off; the app auto-accepts invites.
- **People are client-side** (`app/src/people.js`, pure, tested), saved in account data
  **`fit.simas.inbox.people`**: `{people: {pid: {name, rooms, defaultRoom, nameSource, about}}, dismissed,
  unlinked, archived: {key: ts}, pinned: {key: ts}, lists, invites, replyWindowHours, quickReactions,
  contactPromptsDismissed}`. Item keys: `p:<pid>` (person) / `r:<roomId>` (single room).
- **Room kinds** (`classifyRoom`): dm / group / connection (bridge-bot chats) / space. bridgev2 marks
  DMs `com.beeper.room_type: dm`; an unmarked room with a name or >1 other person is a group; iMessage
  uses `fi.mau.imessage.is_group`. Groups never sit inside a person. Unnamed groups are titled by
  members (`groupTitle`: "Jonas, Ugnė, Tomas +2", contact names first).
- **Networks** (`networks.js`): whatsapp, telegram, facebook, instagram, imessage, **sms**
  (`imessage-sms`), signal, matrix.
- **Combining** (`autoMerges`): same phone (last 9 digits) or same iCloud contact card ⇒ automatic;
  name-only ⇒ suggestion. Unlink adds the room to `unlinked`. A person can have two chats on one app;
  the header shows one badge per app.
- **Which app a message goes out on** (`chooseChannel`): 1) picked by hand in this thread 2) where they
  last wrote within `replyWindowHours` (12 h) 3) default app 4) last used. Replies go to that message's room.
- **Names** (his rule: he decides; default = iCloud contacts): typed in Inbox > phone book > app name.
  Phone book = compose service `contacts` (`server/contacts.py`, iCloud CardDAV with
  `ICLOUD_USER`/`ICLOUD_APP_PASSWORD` in server/.env — never in chat) → account data
  `fit.simas.inbox.contacts`. Contact page shows/edits the whole card (only changed fields, If-Match).

## What the app does (details in `references/features.md`)

- **Chat**: long-press/right-click → reactions (Telegram mapped to its allowed set) + Reply · Edit ·
  Forward · Copy · Delete-for-everyone (finger-sized, labelled). ↑ on the Mac edits the last message.
  Formatting (*bold* _italic_ ~strike~ `code` > quote) both ways, @mentions in groups, polls (vote +
  create), location, voice notes (player with progress line, 1×/1.5×/2×, **transcribed to text**),
  photos full screen (pinch/double-tap zoom, swipe down), HEIC → JPEG before sending, paste/drag
  files, plan banner "Add to calendar", reply-suggestion chips (Mac: ⇥ Tab).
- **Ticks**: ✓ on sky, ✓✓ delivered, coloured ✓✓ seen (no "Seen" text).
- **Contact page (WhatsApp-style)**: big photo, name, number, Chat · Call · Mute, Media/links/docs page,
  notifications, pin, disappearing messages, About (learned note), contact card, apps, groups in common,
  Lists, Block / Delete. **Group page**: members (message / add to contacts / remove), add members,
  invite link, rename, photo, reactions switch, leave.
- **iPhone share sheet**: "Inbox" share extension + people suggestions (message intents) — see features.md.
- **Inbox**: two filter rows (All · Unread · Groups · Lists · Archived / app badges), swipe or
  right-click → Pin · Mute · Read/Unread · Archive, message requests (Accept / Delete), Lists with
  invites ("Ačiū, jau susitariau - kitą kartą! 🎾").
- **Since 29 Nov** (details in features.md › "29 Nov – 1 Dec"): photos/videos show in the chat the moment
  they're sent (local file, ◌ + spinner while uploading); groups show the sender's photo + name in their
  colour; the time is last on the status line (after app dot and ticks); tap a reaction → who reacted;
  Copy shows a "Copied" toast; iPhone haptics on every button; the mic needs a 350 ms hold; composer
  buttons 44 pt; Instagram reels/stories play (server `reels`); a red number on the Settings gear counts
  what needs him (Claude sign-in, logged-out bridges); **dictation**: record → "Aa Text" → sky writes it
  as typed text + "(tekstas padiktuotas, gali būti klaidų)"; media kept in memory capped at 300 MB.
- **Phone layout**: the inbox stays drawn in `.base-layer`; pages slide over it in `.page-layer`
  (edge swipe-back shows the inbox). Keyboard: Capacitor resize none + CSS `--kb`; send keeps focus;
  chat sticks to the newest message on resize; tap outside a field closes the keyboard.

## Notifications (details in `references/push.md`)

- iPhone app: **native APNs** through Sygnal (custom pushkin `server/sygnal/inbox_apns.py`, key on sky
  at `data/sygnal/apns.p8`, `APNS_KEY_ID`/`APNS_TEAM_ID` in .env). Mac/browsers: web push.
- Read anywhere ⇒ cleared everywhere (`readsync` → silent push to the iPhone; open apps clear
  themselves). While he's actively in a chat, no device buzzes for it (self-expiring server rule).
- Reactions notify only when they're to **his** messages (MSC3664), per group opt-in to all.
- Badge = unread **messages** (like the app); archived chats marked read on the server.
- `server/push-watchdog.sh` (cron, 5 min) unsticks Synapse pushers.

## Reply suggestions, plans, learned notes (details in `references/ai.md`)

- Service `suggest`: **Claude (Sonnet) on his subscription** via the server's Claude Code with a
  `claude setup-token` token (`SUGGEST_CLAUDE_TOKEN`) — his choice, 26 Nov; falls back to local
  gemma3:4b. Three different replies (respond / question / offer), **correct Lithuanian with
  diacritics** or English, his tone from `data/suggest/style.md` (server only) + a note per person.
- Learned notes (`fit.simas.inbox.profiles`): who each person is to him + category, from his chats.
- Token watch: daily check, alert + Settings card + **red number on the Settings gear** (no bar) when it
  fails or nears its year. Only real auth errors count; a usage limit ("hit your 5-hour limit") or a
  garbled answer is a hiccup, and a failed daily check retries after an hour.
- Plans agreed in chats (Claude) → "Add to calendar" (Apple Calendar "Simanauskas | Personal").
- **Voice messages → text**: service `transcribe` — Whisper large-v3-turbo on sky (audio never leaves
  sky) + Claude fixes misheard words; progress % and seconds left shown in the chat (a clock moves it:
  Whisper only reports per 30 s window).
- **Dictation** (1 Dec, he likes it): same service writes his recording as the message he'd have typed
  (spelling, diacritics, punctuation, no fillers/false starts, same language and tone). English words
  with Lithuanian endings are written „voice'as“, „meeting'e“ (his convention). **His words**
  (Settings › Dictation words, `fit.simas.inbox.vocab`): his own list (Kraulis = his dog) + names from
  contacts/people + corrections learned from his edits (seen twice). Decided 1 Dec: keep Claude for the
  rewrite (local models write poor Lithuanian and sky has no GPU); no fine-tuning. Details in ai.md.
- Local ollama models unload quickly (only fallbacks now), leaving ~7 GB free for Whisper.

## Donna — the personal assistant (own skill: **donna**)

Donna (earlier "Asistentas", then "Tony") is a separate service (`/root/projects/donna`, https://assistant.simas.fit)
with her own skill **donna** — read that for anything about her. Inbox only hosts her front ends: voice
mode (`ui/Voice.jsx`, styles `.vm-*` — never `.voice…`), her chat cards (`DonnaMessage` in Thread.jsx),
the "Ask Donna" App Intent and her notification buttons (push.md). Keep assistant logic out of this repo.

## People (personal CRM, from 28 Nov)

- Service `people` (`server/people/people.py`, profile `people`, on with SUGGEST=1): nightly 01:30 UTC
  reads the day's DMs straight from Synapse's DB as read-only role `inbox_reader`
  (`PEOPLE_DB_PASSWORD`), asks Claude per person → `data/people/people.db`, published as a JSON file
  (account data `fit.simas.inbox.crm`). His edits: `fit.simas.inbox.crm_edits` (always win; `why`
  reasons fed back as corrections). Who-is-who comes from the app: `fit.simas.inbox.directory`.
- Circles (his choice, 28 Nov): family (incl. partner), close friend, friend, colleague (current or
  past), client, acquaintance, service. Old "partner"/"former colleague" values are read as family/colleague. **Tennis etc. are tags**, not circles. Strength 0–100 suggested; he corrects.
- iCloud groups only for circles HE set/confirmed (suggestions stay in Inbox).
- iCloud (via `contacts`, queue `fit.simas.inbox.contact_requests_auto`): org/title only where the card
  is empty, conflicts asked in the app; an "— Inbox —" block in the note; groups per circle + tag.
- App: contact page "How you know …" + facts; People page (Inbox chip "People") with Lost touch.
- **Full-history `--backfill` waits until the Messenger export (and LinkedIn archive) are imported.**

## Server, bridges, history (details in `references/server.md`)

- WhatsApp hides many numbers behind linked IDs: `server/lidmap.sh` (cron) publishes the bridge's
  lid→number map so those chats match contacts. Same full name on several iCloud cards = one person.
- Own patched bridge builds on sky (`.env` image overrides): Messenger (deep encrypted history),
  iMessage (full history, real dates, voice notes as ALAC CAF), WhatsApp (online-while-viewing hook).
- History can only be added when a bridge **creates** a chat. Refill = rebuild the chat, or
  `start-chat <id>` via the bridge bot for a missing one. Telegram syncs up to 200 chats.
- Messenger chats switched to encryption can lack history even with the backup PIN entered; his
  **Facebook data export** (JSON, ~1,900 chats, 777k messages since 2008) is being imported since 1 Dec
  as read-only **history rooms** attached to the live chat (container `fbimport`, resumable; details in
  server.md). It loads Synapse heavily (~130 % CPU) while running.
- Instagram reels arrive as a picture when they come through the bridge's catch-up ("forward
  backfill"); service `reels` asks the bridge to fetch the video (provisioning `resolve_media`).
- **Disk**: sky's 100 GB filled on 29 Nov (backups had grown to 8 GB each by including the ollama and
  whisper models) and Postgres stopped. Backups now leave the models out (~190 MB each). Synapse
  media (~29 GB) is the biggest item; check `df -h /` before big imports or image builds.

## Working on it

- Work in `/root/projects/inbox` on sky; `git pull` first. The server runs from this same checkout, so a server
  change is live after `cd server && docker compose up -d <service>` — commit it too (setup.sh must reproduce sky).
- Before touching: `references/server.md` (server/bridges/history), `references/push.md`
  (notifications), `references/ai.md` (suggest service), `references/features.md` (app UI),
  `references/testing.md` (tests).
- No node on sky: run `npm test` / `npx vite build` in Docker `node:22-alpine`. For UI, run the dev
  Synapse + mock bridge on port **18008** (8008 is the real Synapse) and the app with vite in Docker, then
  drive it with `mcr.microsoft.com/playwright:v1.52.0-noble` (`npm i playwright@1.52.0` inside) at
  iPhone size — recipe in testing.md. For his screen recordings, cut frames
  with the `linuxserver/ffmpeg` image into contact sheets.
- Acting as him on sky: the double-puppet as_token in `data/synapse/doublepuppet.yaml` with
  `?user_id=@s:matrix.simas.fit`. Bridge commands: send to the bot's management room
  (`@facebookbot`, `@telegrambot`, …).
- **Never put real names, numbers, messages or account owners' names into tests, commits or the
  repo** (made-up data only). Secrets (app passwords, .p8 keys, tokens) never in chat: he types them
  into sky via `read -rsp`. Changes to sky's SSH config need his explicit OK.
- Explain in plain words; give commands in separate copyable blocks; report what was tested and what
  only he can verify on his phone (haptics, keyboard behaviour, real memory use).
- **Several Claude sessions may work in `/root/projects/inbox` at once** (seen 1 Dec: voice mode + Facebook
  import in one, chat features in another). `git pull` before editing, commit only your own files,
  and don't touch another session's unpushed commits. Production changes on sky (copying service
  files, `docker compose up`) need his go-ahead in that conversation.

## Open items

- **Mac-free iMessage (`imessage2`, rustpush) — tried 28 Nov 2026, BLOCKED by Apple**: Apple ID login +
  2FA + NAC with the Air's hardware key (`data/imessage2/hardware-key.txt`, from `imessage-hw.py`) all
  worked; device activation at albert.apple.com fails `SIGNATURE_VERIFICATION_FAILED` (Apple stopped
  accepting the public legacy FairPlay cert, ~Nov 2026). Also: Android-ADI anisette is refused since
  ~21 Nov, so it uses the Mac-based `new.ani.sidestore.io`. Bridge stopped, profile removed, login
  state wiped. Goal: once it works, iMessage runs from sky alone and the MacBook Air is retired.
  Kept for that: source checkout `server/bridge-src/rustpush-imessage` (not in git; moved from
  /root on 3 Dec), patches `server/imessage2/*.patch`, `build-imessage2.sh`, the `imessage2`
  compose service and `data/imessage2` (hardware key, config). The built image did NOT come over
  in the 3 Dec server move: rebuild with `./build-imessage2.sh` (~30 min) before retrying. Retry
  when OpenBubbles/rustpush or jasonlaguidice/imessage ship an activation fix: `server/imessage2-watch.py`
  checks both daily (cron 09:23 UTC) and Donna tells him in her chat when a commit or release mentions it. The bridge did NOT redact
  password messages — redact them yourself (`redaction_retention_period: 1h` now).
  **4 Dec 2026: fix shipped upstream** (jasonlaguidice/imessage 68fe7f5, new FairPlay pair; untested
  against Apple by its author). Rebuilt at 4437cce (v0.0.4; needed `apt install docker-buildx`,
  missing after the server move). **Logged in 4 Dec 11:25 UTC — Apple registration OK** (login id
  D:8439856968, iCloud contacts synced, CloudKit backfill off). `imessage2` added to COMPOSE_PROFILES;
  watcher cron commented out. Login was: management room (`data/imessage2/mgmt-room`) with
  @imessage2bot, `login external-key`, paste hardware-key.txt; secrets redacted via the doublepuppet
  token (`?user_id=`). Inbox already maps `imessage2` → iMessage (app/src/networks.js).
  **Tested both ways with Ilona 4 Dec; old `imessage` (BlueBubbles) bridge stopped, container removed,
  dropped from COMPOSE_PROFILES** (its data/registration kept: `docker compose --profile imessage up -d
  imessage` brings it back if the Air is still around). The 28 old BlueBubbles rooms keep their history
  but are dead for sending; new chats get new imessage2 rooms. MacBook Air can retire, BUT imessage2 presents itself to Apple as the Air
  (its model + serial from hardware-key.txt): do not remove the Air from his Apple ID devices, erase or sell it
  without planning a bridge re-login (`login external-key`). BlueBubbles/Docker/inbox-mac tunnel on it: safe to delete.
  **Old iMessage history (4 Dec):** the old bridge had 736 chats (723 DMs, 13 groups, 35,951 messages;
  `data/imessage/mautrix-imessage.db`). All marked read-only history with `fit.simas.inbox.archive`
  (source `imessage-bluebubbles`) by `server/imessage-history/mark-history.py` (idempotent; writes as the
  old ghost via the old appservice token since he has no state power there). So Inbox never sends there;
  standalone ones sit under the History filter; autoMerges joins a new imessage2 room to the old one by
  phone/contact card, bringing the history into the thread. 75 people had defaultRoom on an old room:
  cleared (backups in `server/backups/imessage-history/`). Keep `data/imessage` — it is the map of old rooms.
  Starting iMessage chats from Inbox: `app/src/imessage.js` (sends `start-chat` to the imessage2 bot chat;
  the old `pm` is gone). Used by the group member "Message" button and a "Start new iMessage" button on
  history-only old iMessage threads (links the new room into that thread and makes it the default).
  Live chats pre-opened 4 Dec by `server/imessage-history/open-live-chats.py` (start-chat per saved person
  with old 1:1 iMessage; nothing sent): 90 opened, 20 "not found on iMessage" (log
  `data/imessage2/open-live-chats.log`). The app's autoMerges joined them and refilled defaults itself; only
  Mindaugas Rupsys needed his iMessage default set by hand. Lesson: clearing a defaultRoom lets the app pick
  the newest chat (often WhatsApp) — repoint defaults, don't just clear them.
- **Card links (4 Dec 2026):** sky writes each person's chat accounts onto their iCloud card as `X-INBOX-ID:<matrix
  user id>` (invisible; iCloud keeps it) plus `X-SOCIALPROFILE;type=facebook` for Messenger. contacts.py: parses them
  into `u`, publishes cards that have only `u`, writes them on create/update requests (`users`), and an hourly
  `link_pass` (also `python /app/contacts.py --link [--dry-run]` in the container) adds missing ones for people tied
  to exactly one card by phone/email/link, or by identical full name to a name-only card. Backfill: 124 cards
  (`data/contacts-link-backfill.log`). App: `contactMatch` checks `user` first (`by: 'link'`, anchors autoMerges).
  iPhone edits SOMETIMES drop the X-INBOX-ID lines (Mindaugas's edit kept them, Domas's at 14:47 4 Dec removed them),
  so the 10-minute refresh self-heals (`heal`), and sky remembers links in `data/contacts/contact-links.json` (card UID ->
  accounts) to restore them on cards with no number/email. Facebook profile line written Apple-style with `x-user=`
  (`fb_profile`); 55 cards rewritten from the first format, which Contacts didn't show. Ieva's thread name now
  comes from her card (manual name cleared).
  **Openable profiles (4 Dec):** the link pass now covers every one-to-one chat (not only saved people) and
  also links by a full name exactly one card has (52 such). `enrich_card` adds Apple-style X-SOCIALPROFILE for
  Facebook (fbid), Instagram (username) and WhatsApp (number, incl. hidden `lid-` via whatsmeow_lid_map), and an
  `itemN.URL:tg://user?id=` labelled Telegram (confirmed 4 Dec: opens Telegram on his iPhone); never duplicates (`profile_keys`). First run: 174 cards.
  **Event-driven since 4 Dec:** contacts runs on image `local/inbox-people` (psycopg) and reads Instagram usernames
  (instagram.ghost) + WhatsApp hidden-number map (whatsapp.whatsmeow_lid_map) directly as `inbox_reader` (SELECT
  granted on just those tables). Main loop = Matrix /sync long-poll as him (start token from a no-rooms filter;
  a full first sync of 3,260 rooms times out; position kept in `data/contacts/sync.json`): contact requests run
  at once (~0.5 s), a member join in a one-to-one chat or a changed person links that chat (`link_pass(rooms=…)`,
  ~3 s), iCloud read every 10 min with `heal()` repairing dropped links, full `link_pass` daily. No cron.

- Facebook/Messenger history import: running since 1 Dec (`--only unmatched` first, then `--only
  matched` after his Mac uploads the media with `imports/facebook/upload-media.sh`). Then the people
  `--backfill`.
- Media memory cap (300 MB) is verified in code only — ask him how Activity Monitor looks on the Mac.
- iMessage has no login-state check (health covers the four bridgev2 bridges only).
- Not built: GIF/sticker picker, view-once media, starred messages, grouping by learned categories,
  recent-photos grid. iMessage stays basic (no edit/delete/polls: Air on Big Sur, Private API off).
- Rotate the App Store Connect API key (advised).
