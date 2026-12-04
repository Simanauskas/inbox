#!/usr/bin/env python3
"""Give people who have old iMessage history a live chat on the new bridge (imessage2).

After the BlueBubbles bridge was switched off (4 Dec 2026), its rooms became read-only history,
so people you usually iMessage had no iMessage left in Inbox's app picker until they wrote first.
For each saved person with a one-to-one old iMessage chat, this opens the chat on the new bridge
(`start-chat <number or email>` in the bridge's command chat; nothing is sent to the person), adds the
new room to that person's thread, and makes it their default where iMessage/SMS was the default before
(from backups/imessage-history/people-right-before-write.json), unless he has picked another since.

    python3 -I imessage-history/open-live-chats.py --dry-run
    python3 -I imessage-history/open-live-chats.py [--limit N]
"""
import json, os, re, sqlite3, subprocess, sys, time, urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HS = "http://127.0.0.1:8008"
PEOPLE = "fit.simas.inbox.people"
PAUSE = 5  # seconds between lookups at Apple
env = dict(l.strip().split("=", 1) for l in open(f"{HERE}/.env") if "=" in l and not l.startswith("#"))
ME = f"@{env['ADMIN_USER'].strip(chr(34))}:{env['SERVER_NAME'].strip(chr(34))}"
tok = re.search(r'^as_token:\s*"?([^"\n]+)"?', open(f"{HERE}/data/synapse/doublepuppet.yaml").read(), re.M).group(1)
MGMT = open(f"{HERE}/data/imessage2/mgmt-room").read().strip()
q = lambda s: urllib.parse.quote(s, safe="")
dry = "--dry-run" in sys.argv
limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None


def api(method, path, body=None):
    url = f"{HS}{path}{'&' if '?' in path else '?'}user_id={q(ME)}"
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=30).read() or b"{}")


def live_portals():
    out = subprocess.run(["docker", "compose", "exec", "-T", "postgres", "psql", "-U", "synapse", "-d", "imessage2", "-tA",
                          "-c", "select id, mxid from portal where mxid is not null and mxid != ''"],
                         cwd=HERE, capture_output=True, text=True, check=True).stdout
    return dict(l.split("|", 1) for l in out.split() if "|" in l)


def portal_id(target):
    return ("mailto:" + target.lower()) if "@" in target else ("tel:+" + re.sub(r"\D", "", target))


def open_chat(target):
    """start-chat in the bridge's command chat; returns the new room id, or the bot's reason."""
    before = api("GET", f"/_matrix/client/v3/rooms/{q(MGMT)}/messages?dir=b&limit=1")["chunk"]
    since = before[0]["origin_server_ts"] if before else 0
    api("PUT", f"/_matrix/client/v3/rooms/{q(MGMT)}/send/m.room.message/open{int(time.time()*1000)}",
        {"msgtype": "m.text", "body": f"start-chat {target}"})
    for _ in range(20):
        time.sleep(1.5)
        for e in api("GET", f"/_matrix/client/v3/rooms/{q(MGMT)}/messages?dir=b&limit=5")["chunk"]:
            if e["origin_server_ts"] <= since or not e["sender"].startswith("@imessage2bot:"):
                continue
            body = e["content"].get("body", "")
            if body.startswith("Looking up"):
                continue
            m = re.search(r"matrix\.to/#/(![A-Za-z0-9_.=-]+(?::[a-z0-9.-]+)?)", body)
            return (m.group(1), None) if m else (None, body[:160])
    return None, "no answer from the bridge"


cfg = api("GET", f"/_matrix/client/v3/user/{q(ME)}/account_data/{PEOPLE}")
before = json.load(open(f"{HERE}/backups/imessage-history/people-right-before-write.json"))["people"]
db = sqlite3.connect(f"file:{HERE}/data/imessage/mautrix-imessage.db?mode=ro", uri=True)
old = {m: g for m, g in db.execute("select mxid, guid from portal where mxid != ''")}
live = live_portals()

todo = []  # (person id, target)
for pid, p in cfg["people"].items():
    ts = [old[r].split(";")[-1] for r in p.get("rooms", []) if r in old and old[r].startswith("iMessage;-;")]
    ts = [t for t in ts if re.fullmatch(r"\+?\d{8,}", t) or ("@" in t and "." in t)]
    if ts:
        todo.append((pid, ts[0]))
print(f"{len(todo)} people with old iMessage history; {sum(1 for _, t in todo if portal_id(t) in live)} already have a live chat")
if dry:
    sys.exit(0)

opened, failed = {}, []
n = 0
for pid, t in todo:
    room = live.get(portal_id(t))
    if not room:
        if limit is not None and n >= limit:
            continue
        n += 1
        room, why = open_chat(t)
        if not room:
            failed.append((cfg["people"][pid].get("name"), t, why))
            print("  not opened:", cfg["people"][pid].get("name"), t, "-", why, flush=True)
        time.sleep(PAUSE)
    if room:
        opened[pid] = room
print(f"opened or found {len(opened)}, not opened {len(failed)}", flush=True)

# one write, from a fresh copy (the app may have changed it meanwhile)
cfg = api("GET", f"/_matrix/client/v3/user/{q(ME)}/account_data/{PEOPLE}")
json.dump(cfg, open(f"{HERE}/backups/imessage-history/people-before-live-chats-{time.strftime('%Y%m%d-%H%M')}.json", "w"))
added = defaults = 0
for pid, room in opened.items():
    p = cfg["people"].get(pid)
    if not p:
        continue
    for other in cfg["people"].values():
        if other is not p and room in other.get("rooms", []):
            other["rooms"].remove(room)
            if other.get("defaultRoom") == room:
                other["defaultRoom"] = None
    if room not in p.setdefault("rooms", []):
        p["rooms"].append(room); added += 1
    cfg["unlinked"] = [r for r in cfg.get("unlinked", []) if r != room]
    was = before.get(pid, {}).get("defaultRoom")
    if was in old and (p.get("defaultRoom") in (None, was) or p.get("defaultRoom") in old):
        p["defaultRoom"] = room; defaults += 1
api("PUT", f"/_matrix/client/v3/user/{q(ME)}/account_data/{PEOPLE}", cfg)
print(f"added to threads {added}, iMessage default restored {defaults}")
