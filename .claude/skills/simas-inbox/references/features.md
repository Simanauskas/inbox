# Inbox app features (app/src)

## Bridge capabilities first

Every bridged room has state **`com.beeper.room_features`** with the state key = the bridge id
(e.g. `matrix.simas.fit/whatsapp`, **not ""**). `room.features` comes from sync; for rooms cached before,
`client.loadFeatures` reads the full room state and picks it out (also power levels, topic,
disappearing timer). Offer a feature only where it says so. iMessage/SMS have no features event.

| | WhatsApp | Messenger | Instagram | Telegram |
|---|---|---|---|---|
| Edit | 15 min | 15 min, 5× | 15 min, 5× | any time |
| Delete for everyone | 2 days | ✓ | ✓ | ✓ |
| Polls | ✓ (`extev_polls: true`) | groups, multi-choice only | – | ✓ (`extev_polls: true`) |
| Location | ✓ | – | – | – |
| Disappearing messages | 1d/7d/90d | – | – | 1d…1y |
| Block / delete chat | ✓ | ✓ | ✓ | ✓ (+ delete for both) |
| Group: add/remove/rename/photo | ✓ (+ invite link) | ✓ | ✓ | add/remove/rename |
| Message requests | – | ✓ | ✓ | – |
| Reactions | any | any | any | only `allowed_reactions` |

## Chat (`ui/Thread.jsx`)

- **Message menu** (long-press / right-click): emoji row (his `quickReactions`; Telegram mapped via
  `emoji.js` `reactionsFor`/`allowedReaction`; ＋ panel) and labelled tools Reply · Edit · Forward ·
  Copy · Delete (finger-sized; fits a 320-px iPhone SE).
- **Edit**: ↑ in an empty box on the Mac or the menu; Enter saves, Esc cancels; m.replace with
  m.new_content (`client.edit`, `canEdit`). **Delete**: redaction (`client.redact`, `canDelete`).
- **Forward** (`ForwardSheet`) → `client.forward` copies the content (media reused by mxc) to the
  chosen person's usual app.
- **Formatting**: `format.js` `markdownToHtml` (*bold* _italic_ ~strike~ `code` ```block``` > quote,
  @mentions) → `formatted_body`; received HTML shown by `ui/Rich.jsx` (tag whitelist, http(s) links,
  mentions as @Name, scripts/styles dropped).
- **@mentions** in groups: `mentionQuery` → member list above the box (Tab/Enter picks) →
  `m.mentions` + matrix.to links.
- **"···" menu** next to the photo button when the room allows: Poll (`PollSheet` →
  `client.sendPoll`, MSC3381) and Location (`navigator.geolocation` → m.location; Info.plist text).
- **Polls**: `org.matrix.msc3381.poll.start/.response`; `pollOf`/`tallyPoll`; card shows results and
  who voted; tap to vote (`client.vote`).
- **Photos**: fixed aspect ratio; `useMedia` starts from `client.mediaCached` (no flash); tap → full
  screen `Viewer` (pinch, double-tap zoom, drag, swipe down / ✕ closes; iPhone: hold to save; web:
  Save). **Videos**: first frame as preview. **Voice**: MediaRecorder (WhatsApp needs Ogg/Opus,
  `ogg.js`; iMessage gets mp4 → ALAC CAF on sky); playback speed 1×/1.5×/2× remembered per device.
- **Ticks** (`deliveryStatus`): ✓ on sky, ✓✓ delivered (bridge bot receipt), coloured ✓✓ seen.
- **Typing** in the header; WhatsApp typing needs `fit.simas.inbox.viewing` events every 30 s while
  the chat is open (sky's patched WhatsApp bridge shows him online then — he agreed).
- **Call button**: hand-off only (wa.me, FaceTime audio/video, fb-messenger://, phone).
- **Banners**: save to contacts, list invite, plan "Add to calendar", message request (Accept/Delete).
- **Read receipts** only while really looking (`looking.js`).
- **Keyboard / layout**: Capacitor Keyboard resize none + `--kb` CSS var; `.page-layer` bottom =
  `--kb`; send button `preventDefault`s pointerdown (keyboard stays up); `ResizeObserver` keeps the
  newest message in view; `tapToDismissKeyboard` (touch outside a field, not in the composer).

## Contact page (`ui/Person.jsx`)

Name (rename), full iCloud card (view/edit), About (learned note + his own text; Enter saves), Lists,
apps (default / unlink / add a chat), **Chat settings** (`ui/ChatSettings.jsx`: disappearing
messages, block, delete chat).

## Group info (`ui/Group.jsx`, `group.js`)

Name/description (editable where power allows), members (Inbox name > card > app name; You, admins,
A–Z; Admin = power ≥ 50), tap a member → Message (existing chat, else `createDM(ghost)`; iMessage via
`pm +number` in its bot chat) / View contact / Add to contacts / Remove. Add members (people with a
1:1 chat on that app, or a number on WhatsApp → invite), WhatsApp invite link (`!wa invite-link`,
command + answer hidden by `isGroupCommand`), reaction notifications switch, chat settings (+ group
photo), Leave. `groupCaps` per bridge; rights from power levels (`canDo`).

## Inbox list (`ui/Inbox.jsx`)

- Filters in two rows: All · Unread · Groups · Lists · Archived (with count), then the app badges.
- Preview = newest message or reaction ("Laura reacted ❤️ to …"); own last message shows ticks.
- Unread = server counts; muted chats: grey count + 🔕. Pinned chats first (📌).
- Swipe left / two-finger swipe / right-click: **Pin · Mute · Read/Unread · Archive** (336 px).
- No `content-visibility` on rows (Safari left them blank under a page).
- On phones the inbox stays mounted under pages (`.base-layer`/`.page-layer`, App.jsx), so swipe-back
  (`useEdgeSwipeBack`, from the left 24 px) reveals it and it keeps its scroll.
- Web app shows "A new version of Inbox is ready. Update" (`useUpdateCheck`).

## Lists and invites (`lists.js`, `ui/Lists.jsx`)

Stored in the people account data: `lists {id: {name, members: [{key, room}]}}`, `invites {id: {listId,
text, when, minutes, place, sent, status, with}}`. Pick people → one message sent privately to each
via `chooseChannel`; replies shown per person; Confirm → note to the others (default "Ačiū, jau
susitariau - kitą kartą! 🎾") → Add to calendar.

## iPhone app specifics

Capacitor 8 (SPM), appId `fit.simas.inbox`, iOS 16+. Plugins: file-picker (photo library opens
directly), biometric-auth (Face ID lock), app-launcher, keyboard, push-notifications 8.1.3,
calendar. Info.plist usage texts: photos, camera, microphone, Face ID, calendars, location.
`.github/workflows/ios.yml`: archive unsigned → ad-hoc sign with entitlements → export with
automatic App Store signing (App Store Connect API key secrets) → TestFlight; build number = run number.

## Share sheet (since 27 Nov)

- **Share extension** `app/ios/App/ShareExtension` (target ShareExtension, bundle id
  `fit.simas.inbox.ShareExtension`, display name "Inbox"): copies shared photos/videos/files into the
  App Group `group.fit.simas.inbox` (`Shares/` + `pending.json`; links/text in the manifest), notes the
  chat when he tapped a suggested person (`INSendMessageIntent.conversationIdentifier` = Inbox item
  key), then opens `inboxshare://share` (responder-chain `openURL:options:completionHandler:`).
- App: native plugin `InboxSharePlugin` (registered in `MainViewController`, set as root in
  SceneDelegate): `getPendingShare` / `clearShare` / `donate`. `native.js` `takePendingShare` on
  launch + resume → known chat ⇒ open it, else `ShareSheet` "Send to…"; items go into that chat's
  composer (`shareDraft.js`). Sending a message calls `donateConversation` (INSendMessageIntent with
  name + avatar, at most every 10 min per chat) so iOS suggests people with the Inbox badge.
- Apple setup (done 27 Nov on the developer account): App Group `group.fit.simas.inbox`, enabled on
  `fit.simas.inbox`, App ID `fit.simas.inbox.ShareExtension` with the group. The build's API key can
  sign but can't register identifiers/capabilities ("Authentication failed / No profiles"): new
  capabilities or extensions need these portal steps first. The workflow ad-hoc signs the .appex with
  `ShareExtension.entitlements` before export.
- Project edits were made with Ruby `xcodeproj` (docker `ruby:3.3-slim`), not by hand.

## 27 Nov fixes
- Contacts: several cards with the same full name = one person (fullest card used); before, duplicates
  blocked the name match and the "add to contacts" prompt kept coming.
- ConfirmCard closes as soon as the request is queued (sky's contacts service polls every 20 s); the
  contact page shows "Saving to iCloud…" / the last refusal (`SaveStatus`); the chat prompt hides
  while a create is pending.
- Touch: hover styles off under `@media (hover: none)` (rows stayed grey after scrolling).
- Phone back stack: `useHashRoute` keeps a small stack; the previous page renders in
  `.page-layer.under` (inert, `ctx.background` → Thread doesn't mark read / pause notifications /
  send WhatsApp viewing) under `.page-layer.top`, both keyed by route hash, so swipe-back from a
  contact page reveals the chat (and keeps its scroll).

## Contact page (WhatsApp-style, 27 Nov) and media
- `ui/Person.jsx` Contact: hero (avatar 112, name, formatted number `formatPhone`, app badges), round
  actions Chat · Call (callOptions sheet) · Mute; cards: Media, links and docs (count from
  `loadMedia`), Notifications + Pin chat, chat settings part "settings", About, Contact details
  (collapsed: iCloud card + PhoneBookCard), Apps (default/unlink/add chat), groups in common (by ghost
  id or same number), Lists, then ChatSettings part "danger" (block/delete). Edit (top right) renames.
- `ui/Media.jsx` (route `#/m/<key>`): Media grid / Links / Docs from all the person's rooms
  (`/messages` pages), photos open in the shared `Viewer`.

## Voice messages as text (27 Nov)
Service `transcribe` (`server/transcribe/`, profile `transcribe`, TRANSCRIBE=1): faster-whisper
large-v3-turbo int8 (4 threads, models in data/whisper) + Claude clean-up of the text → room account
data `fit.simas.inbox.transcripts` {t: {event_id: {text, lang, raw?, pending?, error?}}, requests}.
Progress: the service writes {pending, progress %, eta ms} every ~3 s (Whisper = first 90 %, clean-up
the rest; RATE learned per run); the app shows a filling line "Transcribing 45% · ~12 s left"
(`TranscribeProgress`, counts down locally). Voice player (`Audio`): play/pause, a line that fills as
it plays (tap/drag to seek), elapsed / total time, 1×/1.5×/2×. New voice notes automatically (~1–2× their length), older ones via the "Transcribe" button
(`client.requestTranscript`, adds to `requests`), "Transcribe again" sets `redo`. App: `Transcript`
under the player; previews show "🎤 <text>".

## WhatsApp hidden IDs → numbers (27 Nov)
`server/lidmap.sh` (cron 30 min, setup.sh) publishes the bridge's `whatsmeow_lid_map` as account data
`fit.simas.inbox.lidmap` {map: {lid: number}}; `buildModel` → `setLidPhones` → `phoneFromUser` gives
`@whatsapp_lid-…` ghosts their real number (contact matching, merging, calls, groups in common).
- HEIC photos (iPhone) are converted to JPEG in the app before sending (matrix.js heicToJpeg, ≤4096 px): WhatsApp's bridge rejects image/heic and Synapse can't thumbnail it.

## 28 Nov fixes
- **Chat keeps the newest message in view when the keyboard opens**: `.timeline` is now
  `flex-direction: column-reverse` with one `.timeline-inner` child, so the browser anchors the
  list at the bottom (scrollTop 0 = newest, negative going up). The old ResizeObserver
  stick-to-bottom never worked on the iPhone. Older pages load above without jumping; when
  reading further up, new messages don't move the view. native.js also fires `inbox:keyboard`
  on keyboard show/hide → Thread pins to the bottom for ~30 frames.
- Message box: an empty box stays one line (Safari counted a wrapped placeholder in
  scrollHeight); placeholder `nowrap` + ellipsis.
- **Attach sheet like Telegram** (phone): camera and ··· buttons gone; one paperclip opens
  `AttachSheet` — Camera tile + newest 90 photos/videos at once (numbered multi-select, Send N /
  Add a caption), "All photos" (Apple picker), limited-access "Choose more", tabs Gallery · File
  (`pickDocuments`) · Location · Poll. Native methods in `InboxSharePlugin.swift`: `recentPhotos`
  (PhotoKit, thumbs cached in tmp/InboxThumbs), `exportAssets` (originals incl. edits),
  `manageLimitedPhotos`, `openSettings`. Older builds without them get a "Choose photos" tile.
  Mac/web keeps + (file picker) and ··· (poll, location).

## 29 Nov – 1 Dec (chat, composer, Settings)

- **Keyboard stays up after Send** (`keepTyping`/`sendTap`: stop pointerdown *and* mousedown; refocus
  inside the same tap if iOS moved focus).
- **Photos/videos show at once** (`client.startFile` / `sendFiles`): a local echo with the file's blob
  URL, status `uploading` (◌ + dimmed + spinner), then upload and send with the same txn id; the real
  event reuses the picture (`localMedia` mxc → blob). Failed upload → "Not sent. Tap to retry" (keeps the
  File). Several files appear together.
- **Media memory cap**: `mediaUrl` blob cache is LRU by bytes, `MEDIA_BUDGET` 300 MB, nothing used in the
  last minute is dropped; preloading unchanged. (His Mac tab had reached 1.3 GB.)
- **Groups**: sender photo beside the last message of their run (`withAvatar`, `.msg-avatar`), name in
  their colour (`nameColor`, same palette as initials). One-to-one chats unchanged (his choice).
- **Status line order**: edited · app dot · ticks · **time last** (his wording: time last in line).
- **Reactions**: pills are buttons → `WhoReacted` sheet (photo, name, "You", tapped emoji first); counts
  one per person (bridges can repeat a reaction).
- **Copy** → menu closes + "Copied" toast (`toast()`/`Toaster` in common.jsx, `copyText` with
  execCommand fallback); Settings copy buttons too.
- **Haptics** (`@capacitor/haptics` 8.0.2, `haptic()`/`buttonHaptics()` in native.js): light on every
  button tap (document click capture), medium on message long-press, heavy when recording starts.
- **Mic**: hold 350 ms to record (`micHold`); a quick tap shows "Hold to record". Recording bar and
  compose row are keyed (`rec` / `compose`) so the release can't click Send. Composer buttons 44 pt,
  12 px from the screen edge.
- **Dictation**: recording bar has **Aa Text** next to Send → `client.dictate(blob, ms, onProgress, room)`
  uploads the audio (not a message), files a request in global account data `fit.simas.inbox.dictate`,
  waits for {text, lang}; "Writing your message out 45%" line (`DictateProgress`); text goes into the box
  + "(tekstas padiktuotas, gali būti klaidų)" (English: "(dictated, may contain errors)"); he checks and
  sends. On send, `wordFixes(dictated, sent)` (format.js, tested) → `client.learnWords` → vocab edits.
- **Settings › Dictation words** (`VocabSettings`): add/remove words; learned ones marked "learned";
  removing a learned word puts it in `removed` so it isn't learned back.
- **Instagram reels/stories**: an unresolved one (`com.beeper.unresolved_media`) shows ▶ over its picture
  (`Reel`) → `client.requestReel` (room account data `fit.simas.inbox.reels`); the bridge edits it into a
  video (`com.beeper.dont_render_edited` → no "edited"). Shared posts show a short link instead of
  "[url](url)"; previews say "🎬 Reel" / "📖 Story".
- **Red number on the Settings gear** (`settingsAlerts`): Claude sign-in trouble + bridges not ok in
  `fit.simas.inbox.health` (ignored if not checked for a day). Settings › Connected apps shows the problem
  on that bridge's row. The old blue "sign-in needs renewing" bar is gone.

## Voice mode and chat — Donna, the assistant (Dec 2026)

- Opens from the **Action Button / Shortcuts / Siri** ("Ask Donna", App Intent in
  `app/ios/App/App/AssistantIntent.swift`; the plugin's `takeAssistantRequest` + `assistant` event hand it
  to the web app) or the **mic in the Inbox header** (Mac too). `app/src/ui/Voice.jsx`, `app/src/assistant.js`.
- Listens at once and ends the turn itself (`vadStep`: noise floor, then ~1.1 s of quiet; tested in
  `assistant.test.js`); earcon + haptic on start/stop; tap the orb to finish early or to interrupt the reply;
  "Aa" types instead. Messages/Revolut requests come as a card: Send / Cancel or spoken "taip"/"ne"; after
  sending, "Open chat". Closes itself ~8 s after the last reply.
- Server: the separate assistant service on sky (`/root/assistant`, https://assistant.simas.fit; not part of this
  repo): OpenAI speech-to-text, Claude decides, OpenAI voice for the spoken reply (`/speech/<id>.mp3`). The
  app signs in with its Matrix token (server checks whoami = @s).
- **Donna's chat**: the Matrix account `@donna` (called Tony, `@tony`, until 2 Dec 2026; old messages with fit.simas.tony.* still render) has a direct chat with him (made by the assistant service). Typed
  messages, dictation and voice notes go to the same brain; voice-mode exchanges are copied in (his words marked
  `fit.simas.donna.mirror`). Donna's messages may carry `fit.simas.donna.card` (things to confirm) and `fit.simas.donna.choices` (A/B/C: send, other wordings, change, cancel, or her next-step suggestions; a tap sends the label with `fit.simas.donna.choice`; voice mode posts /choose)
  and `fit.simas.donna.options` (answers to tap); `DonnaMessage` in Thread.jsx draws them and a tap sends the answer
  as a plain message.
