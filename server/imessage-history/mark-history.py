#!/usr/bin/env python3
"""Mark the old BlueBubbles iMessage rooms (bridge switched off 4 Dec 2026) as read-only history.

Writes room state `fit.simas.inbox.archive` (same as the Facebook import) so Inbox never sends there,
keeps them in each person's thread, and joins them to the new imessage2 chat when one appears.
Written as a member of the room with enough power (the old bridge's contact ghost or its bot), using the
old bridge's appservice token. Rooms come from the old bridge's DB (data/imessage/mautrix-imessage.db).

    python3 -I imessage-history/mark-history.py --limit 1      # test on one room
    python3 -I imessage-history/mark-history.py                # all rooms (skips ones already marked)
"""
import json, os, re, sqlite3, sys, urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HS = "http://127.0.0.1:8008"
TYPE = "fit.simas.inbox.archive"
tok = re.search(r'^as_token:\s*"?([^"\n]+)"?', open(f"{HERE}/data/imessage/registration.yaml").read(), re.M).group(1)
# his own double-puppet token: he is in every room, so it can read each room's power levels
dp_tok = re.search(r'^as_token:\s*"?([^"\n]+)"?', open(f"{HERE}/data/synapse/doublepuppet.yaml").read(), re.M).group(1)
env = dict(l.strip().split("=", 1) for l in open(f"{HERE}/.env") if "=" in l and not l.startswith("#"))
ME = f"@{env['ADMIN_USER'].strip(chr(34))}:{env['SERVER_NAME'].strip(chr(34))}"
q = lambda s: urllib.parse.quote(s, safe="")


def call(method, path, user, body=None, token=None):
    url = f"{HS}{path}{'&' if '?' in path else '?'}user_id={q(user)}"
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token or tok}", "Content-Type": "application/json"})
    try:
        return json.loads(urllib.request.urlopen(req, timeout=30).read() or b"{}")
    except urllib.error.HTTPError as e:
        return {"_err": e.code, "_body": e.read().decode()[:200]}


limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None
db = sqlite3.connect(f"file:{HERE}/data/imessage/mautrix-imessage.db?mode=ro", uri=True)
rows = db.execute("select mxid, guid from portal where mxid != '' order by rowid").fetchall()
done = skipped = failed = tried = 0
for mxid, guid in rows:
    if limit is not None and tried >= limit:
        break
    ident = guid.split(";")[-1]
    tried += 1
    pl = call("GET", f"/_matrix/client/v3/rooms/{q(mxid)}/state/m.room.power_levels", ME, token=dp_tok)
    users = pl.get("users", {})
    need = pl.get("events", {}).get(TYPE, pl.get("state_default", 50))
    cands = [u for u, lv in users.items() if lv >= need and u.startswith(("@imessage_", "@imessagebot:"))]
    cands.sort(key=lambda u: (u.startswith("@imessagebot:"), u))  # prefer the contact's ghost (always joined)
    if not cands:
        print("NO WRITER", mxid, guid); failed += 1; continue
    writer = cands[0]
    cur = call("GET", f"/_matrix/client/v3/rooms/{q(mxid)}/state/{TYPE}", writer)
    if "_err" not in cur and cur.get("source"):
        skipped += 1; continue
    body = {"source": "imessage-bluebubbles", "thread": guid, "participants": [] if ";+;" in guid else [ident], "for_rooms": []}
    r = call("PUT", f"/_matrix/client/v3/rooms/{q(mxid)}/state/{TYPE}", writer, body)
    if "_err" in r:
        print("FAIL", mxid, guid, writer, r); failed += 1
    else:
        done += 1
print(f"marked {done}, already marked {skipped}, failed {failed}, total rooms {len(rows)}")
