"""Instagram reels and stories → playable videos in Inbox.

The Instagram bridge often brings a shared reel in as just its still picture plus a link
(`com.beeper.unresolved_media`): reels that arrive while it catches a chat up ("forward
backfill") are not downloaded. The bridge can fetch one later on request, through its
provisioning API (POST /v3/resolve_media/{event}); it then edits the message into the real
video (m.video), which the app plays like any other video.

This watches all his chats (as @s, through the double-puppet appservice) and asks for that:
  - for every new reel or story as soon as it arrives, and
  - for older ones the app asks for (the ▶ on a reel), listed in room account data

    fit.simas.inbox.reels = {"requests": [event_id], "r": {event_id: {"pending"|"error", "at"}}}

On success the bridge's edit is the answer; "r" only says it's loading or why it failed.
"""
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

HS = os.environ.get("HS", "http://synapse:8008")
USER = os.environ["USER_ID"]
TOKEN = re.search(r'^as_token:\s*"?([^"\s]+)"?', open(os.environ.get("AS_TOKEN_FILE", "/app/doublepuppet.yaml")).read(), re.M).group(1)
TYPE = "fit.simas.inbox.reels"
KEEP = 100  # results kept per chat
# Bridges that can fetch a reel later: sender prefix → (provisioning address, its config for the secret)
BRIDGES = {
    "@instagram_": ("http://instagram:29330", "/app/instagram.yaml"),
}

FILTER = {
    "presence": {"not_types": ["*"]},
    "account_data": {"not_types": ["*"]},
    "room": {
        "timeline": {"limit": 20, "types": ["m.room.message"]},
        "state": {"types": []},
        "ephemeral": {"not_types": ["*"]},
        "account_data": {"types": [TYPE]},
    },
}


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def q(s):
    return urllib.parse.quote(s, safe="")


def matrix(method, path, body=None, params=None, timeout=90):
    qs = urllib.parse.urlencode({"user_id": USER, **(params or {})})
    req = urllib.request.Request(f"{HS}{path}?{qs}", data=json.dumps(body).encode() if body is not None else None,
                                 method=method, headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def secret(path):
    m = re.search(r'^provisioning:\s*\n(?:\s+#.*\n)*\s+shared_secret:\s*"?([^"\s]+)"?', open(path).read(), re.M)
    return m.group(1) if m else None


def bridge_for(ev):
    for prefix, b in BRIDGES.items():
        if ev.get("sender", "").startswith(prefix):
            return b
    return None


def unresolved(ev):
    c = ev.get("content") or {}
    return ev.get("type") == "m.room.message" and isinstance(c.get("com.beeper.unresolved_media"), dict) \
        and "m.relates_to" not in c and bridge_for(ev) is not None


def resolve(ev):
    """Ask the bridge to fetch the video. Returns None when done, else a short reason for the app."""
    addr, cfg = bridge_for(ev)
    body = json.dumps({"com.beeper.unresolved_media": ev["content"]["com.beeper.unresolved_media"]}).encode()
    req = urllib.request.Request(f"{addr}/_matrix/provision/v3/resolve_media/{q(ev['event_id'])}?user_id={q(USER)}",
                                 data=body, method="POST",
                                 headers={"Authorization": f"Bearer {secret(cfg)}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120):
            return None
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read() or b"{}")
        except ValueError:
            err = {}
        log("resolve failed:", ev["event_id"], e.code, str(err)[:200])
        if e.code == 404 or err.get("errcode") == "COM.BEEPER.MEDIA_RELOAD_NEEDED":
            return "Instagram no longer has this video"
        return "Couldn't load the video"
    except Exception as e:  # noqa: BLE001
        log("resolve failed:", ev["event_id"], str(e)[:150])
        return "Couldn't load the video"


def load(room):
    try:
        return matrix("GET", f"/_matrix/client/v3/user/{q(USER)}/rooms/{q(room)}/account_data/{TYPE}")
    except Exception:  # noqa: BLE001
        return {}


def save(room, doc):
    r = doc.get("r") or {}
    if len(r) > KEEP:
        doc["r"] = dict(sorted(r.items(), key=lambda kv: kv[1].get("at", 0))[-KEEP:])
    matrix("PUT", f"/_matrix/client/v3/user/{q(USER)}/rooms/{q(room)}/account_data/{TYPE}", doc)


def handle(room, ev, doc=None, tell=False):
    """tell: the app is waiting on this one (it asked), so keep it posted in account data."""
    eid = ev["event_id"]
    log("resolving", eid, "requested" if tell else "new")
    why = resolve(ev)
    if why is None and not tell:
        return
    doc = doc if doc is not None else load(room)
    doc.setdefault("r", {})
    if why is None:
        doc["r"].pop(eid, None)
    else:
        doc["r"][eid] = {"error": why, "at": int(time.time() * 1000)}
    doc["requests"] = [x for x in doc.get("requests", []) if x != eid]
    save(room, doc)


def requested(room, doc):
    """Older reels the app asked for (the ▶ on a reel picture)."""
    for eid in list(doc.get("requests", [])):
        try:
            ev = matrix("GET", f"/_matrix/client/v3/rooms/{q(room)}/event/{q(eid)}")
        except Exception:  # noqa: BLE001
            ev = None
        if ev and unresolved(ev):
            handle(room, ev, doc, tell=True)
        else:  # gone, or already a video
            doc["requests"] = [x for x in doc.get("requests", []) if x != eid]
            (doc.setdefault("r", {})).pop(eid, None)
            save(room, doc)


def main():
    since = None
    while True:
        try:
            params = {"filter": json.dumps(FILTER), "timeout": "30000"}
            if since:
                params["since"] = since
            res = matrix("GET", "/_matrix/client/v3/sync", params=params)
            for room, r in (res.get("rooms", {}).get("join") or {}).items():
                for ad in (r.get("account_data") or {}).get("events", []):
                    if ad.get("type") == TYPE and (ad.get("content") or {}).get("requests"):
                        requested(room, ad["content"])
                events = (r.get("timeline") or {}).get("events", [])
                done = {((e.get("content") or {}).get("m.relates_to") or {}).get("event_id") for e in events}
                for ev in events:
                    # first sync: only the last day's reels, not the whole history
                    if unresolved(ev) and ev["event_id"] not in done \
                            and (since or time.time() * 1000 - ev.get("origin_server_ts", 0) < 86_400_000):
                        handle(room, ev)
            since = res.get("next_batch", since)
        except Exception as e:  # noqa: BLE001
            log("sync failed:", str(e)[:150])
            time.sleep(10)


if __name__ == "__main__":
    log("watching for Instagram reels")
    main()
