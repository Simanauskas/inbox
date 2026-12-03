# Inbox for Mac

A real Mac app around the Inbox web app (https://inbox.simas.fit). Electron shell, ~200 lines:
`main.js` (window, menus, Dock badge, notifications, ⌥Space, microphone), `preload.js` (what the web app
sees as `window.inboxDesktop`); the web side is `app/src/desktop.js` (+ hooks in `App.jsx`, `main.jsx`).

- Everything you see is the live web app, so every Inbox change reaches the Mac app on its next reload,
  without a new build. A new build is only needed when this folder changes.
- Built by `.github/workflows/mac.yml` (push to `desktop/**` or run it by hand) → GitHub release `mac-v1.0.N`
  with `Inbox-mac.zip` (Apple silicon, ad-hoc signed; no Developer ID yet).
- On sky, `install-mac-app` fetches the newest release to `/root/projects/inbox/releases/Inbox-mac.zip`.

Install / update on the Mac (one line in Terminal; installed this way macOS doesn't block it). It goes to
"Inbox Mac.app" so it never touches the TestFlight iPad app, which is also /Applications/Inbox.app:

    ssh sky cat /root/projects/inbox/releases/Inbox-mac.zip > /tmp/Inbox.zip && rm -rf /tmp/InboxMac && mkdir /tmp/InboxMac && ditto -x -k /tmp/Inbox.zip /tmp/InboxMac && osascript -e 'quit app "Inbox Mac"'; rm -rf "/Applications/Inbox Mac.app" && mv /tmp/InboxMac/Inbox.app "/Applications/Inbox Mac.app" && open "/Applications/Inbox Mac.app"

What it adds over the browser / iPad app:
- Mac window and menus (Edit, View with zoom, Donna, Window); closing the window keeps Inbox running
  (⌘Q quits) so notifications keep coming; Dock icon shows unread count.
- Mac notifications for new messages when Inbox isn't in front (muted chats stay quiet): click opens the
  chat, **Reply** answers inline, Donna's choices are buttons (except photo cards, which need the app open).
- **⌥Space** anywhere (or ⌘D in Inbox): Inbox comes forward and Donna listens. Microphone asked once.
