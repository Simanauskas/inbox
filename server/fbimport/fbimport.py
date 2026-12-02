"""Import Messenger history from a Facebook "Download your information" export into Inbox.

Each exported chat becomes a read-only "Messenger history" room (never the live Messenger chat:
the bridge would send old messages to people). Messages keep their original time (appservice
`ts`) and sender (a history user per person, @fbh_<hash>, named like them; his own as @s). Every
imported event carries content.inbox_archive = "1": a push rule keeps them silent, and Inbox's
services (suggestions, transcription) skip them.

Room state `fit.simas.inbox.archive` = {source, thread, participants, for_rooms}: for_rooms are the
live chats with the same person/group (the app shows the history inside that person's thread).
For chats that already exist in Inbox, only messages older than the live chat's first one are
imported (no duplicates). Photos/videos are uploaded when the file is in imports/facebook/media.

Resumable: progress per thread in STATE/progress.json.

Usage (inside the compose network, as root on sky):
  docker run --rm --network inbox_default -v /root/server/imports/facebook:/fb:ro \
    -v /root/server/data/fbimport:/state -v /root/server/data/synapse/doublepuppet.yaml:/app/dp.yaml:ro \
    -v /root/inbox/server/fbimport/fbimport.py:/app/fbimport.py:ro python:3.12-slim \
    python /app/fbimport.py --plan /state/plan.json [--only unmatched|matched] [--limit N]
"""
import argparse
import hashlib
import json
import mimetypes
import os
import re
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HS = os.environ.get("HS", "http://synapse:8008")
SERVER = os.environ.get("SERVER_NAME", "matrix.simas.fit")
ME = os.environ.get("USER_ID", "@s:matrix.simas.fit")
MY_NAMES = {"simas simanauskas"}
TOKEN = re.search(r'^as_token:\s*"?([^"\s]+)"?', open(os.environ.get("AS_TOKEN_FILE", "/app/dp.yaml")).read(), re.M).group(1)
FB = os.environ.get("FB", "/fb")
STATE = os.environ.get("STATE", "/state")
ARCHIVE = "fit.simas.inbox.archive"
MARK = {"inbox_archive": "1"}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def fix(s):
    """Facebook exports are UTF-8 read as Latin-1 ("Ä…" for "ą")."""
    if not isinstance(s, str):
        return s
    try:
        return s.encode("latin1").decode("utf8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s


def q(s):
    return urllib.parse.quote(s, safe="")


def call(method, path, body=None, as_user=ME, params=None, raw=None, ctype="application/json", tries=5):
    qs = {**({"user_id": as_user} if as_user else {}), **(params or {})}
    url = f"{HS}{path}{'&' if '?' in path else '?'}{urllib.parse.urlencode(qs)}"
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=data, method=method, headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": ctype})
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                time.sleep(2 * (i + 1))
                continue
            try:
                e.msg = f"{e.msg} on {method} {path.split('?')[0][:60]}: {e.read()[:200].decode(errors='replace')}"
            except Exception:  # noqa: BLE001
                pass
            raise
        except (urllib.error.URLError, TimeoutError):
            time.sleep(3 * (i + 1))
    raise RuntimeError(f"{method} {path} kept failing")


# --- history users (one per person in the export) ---------------------------------------

_users = {}
_ulock = __import__("threading").Lock()


def user_for(name):
    if norm(name) in MY_NAMES:
        return ME
    with _ulock:
        if name in _users:
            return _users[name]
    local = "fbh_" + hashlib.sha1(name.encode()).hexdigest()[:12]
    uid = f"@{local}:{SERVER}"
    try:
        call("POST", "/_matrix/client/v3/register", {"type": "m.login.application_service", "username": local}, as_user=None)
    except urllib.error.HTTPError as e:
        if e.code != 400:  # M_USER_IN_USE is fine
            raise
    call("PUT", f"/_matrix/client/v3/profile/{q(uid)}/displayname", {"displayname": name}, as_user=uid)
    # history people never read anything: no notification bookkeeping for them (it filled 5 GB)
    call("PUT", "/_matrix/client/v3/pushrules/global/override/.m.rule.master/enabled", {"enabled": True}, as_user=uid)
    _users[name] = uid
    return uid


def norm(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"[a-z0-9]+", s))


# --- media --------------------------------------------------------------------------------

_media_index = None


def media_path(uri):
    """Find a file from the export (uploaded into FB/media/<part>/...) by its path after messages/."""
    global _media_index
    if _media_index is None:
        _media_index = {}
        root = os.path.join(FB, "media")
        for dp, _, fs in os.walk(root):
            for f in fs:
                p = os.path.join(dp, f)
                i = p.find("/messages/")
                if i >= 0:
                    _media_index[p[i + 1:]] = p
    i = uri.find("messages/")
    return _media_index.get(uri[i:]) if i >= 0 else None


def image_size(path):
    try:
        with open(path, "rb") as f:
            head = f.read(32)
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                return struct.unpack(">II", head[16:24])
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    marker, = struct.unpack(">H", f.read(2))
                    length, = struct.unpack(">H", f.read(2))
                    if 0xFFC0 <= marker <= 0xFFCF and marker not in (0xFFC4, 0xFFC8, 0xFFCC):
                        f.read(1)
                        h, w = struct.unpack(">HH", f.read(4))
                        return w, h
                    f.seek(length - 2, 1)
    except Exception:  # noqa: BLE001
        pass
    return None


def upload(path):
    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
    with open(path, "rb") as f:
        data = f.read()
    r = call("POST", "/_matrix/media/v3/upload", raw=data, ctype=mime, params={"filename": os.path.basename(path)})
    return r["content_uri"], mime, len(data)


def media_content(kind, a):
    """A photo/video/audio/file from the export as a Matrix message (or a note when the file isn't here)."""
    label = {"photos": "📷 Photo", "videos": "🎥 Video", "audio_files": "🎤 Voice message", "files": "📎 File", "gifs": "GIF", "sticker": "Sticker"}[kind]
    path = media_path(a.get("uri", "")) if a.get("uri") else None
    if not path:
        return {"msgtype": "m.notice", "body": f"{label} (not in the Facebook download)", **MARK}
    mxc, mime, size = upload(path)
    name = os.path.basename(path)
    if kind in ("photos", "gifs", "sticker") or mime.startswith("image/"):
        info = {"mimetype": mime, "size": size}
        wh = image_size(path)
        if wh:
            info["w"], info["h"] = wh
        return {"msgtype": "m.image", "body": name, "url": mxc, "info": info, **MARK}
    if kind == "videos" or mime.startswith("video/"):
        return {"msgtype": "m.video", "body": name, "url": mxc, "info": {"mimetype": mime, "size": size}, **MARK}
    if kind == "audio_files" or mime.startswith("audio/"):
        return {"msgtype": "m.audio", "body": name, "url": mxc, "info": {"mimetype": mime, "size": size}, "org.matrix.msc3245.voice": {}, **MARK}
    return {"msgtype": "m.file", "body": name, "filename": name, "url": mxc, "info": {"mimetype": mime, "size": size}, **MARK}


def contents(m, with_media):
    """One exported message → the Matrix messages for it."""
    out = []
    text = fix(m.get("content") or "")
    share = (m.get("share") or {}).get("link")
    if share and share not in text:
        text = f"{text}\n{share}".strip()
    if m.get("call_duration") is not None:
        d = int(m.get("call_duration") or 0)
        text = f"📞 Call ({d // 60}:{d % 60:02d})" if d else "📞 Missed call"
    for kind in ("photos", "videos", "audio_files", "files", "gifs"):
        for a in m.get(kind) or []:
            if with_media:
                out.append(media_content(kind, a))
            else:
                label = {"photos": "📷 Photo", "videos": "🎥 Video", "audio_files": "🎤 Voice message", "files": "📎 File", "gifs": "GIF"}[kind]
                out.append({"msgtype": "m.notice", "body": label, **MARK})
    if m.get("sticker"):
        out.append(media_content("sticker", m["sticker"]) if with_media else {"msgtype": "m.notice", "body": "Sticker", **MARK})
    if text and not (out and re.fullmatch(r"(You|.+) sent (a photo|a video|an attachment|a GIF|a sticker|an audio clip)\.?", text)):
        out.insert(0, {"msgtype": "m.text", "body": text, **MARK})
    return out


# --- one chat -----------------------------------------------------------------------------

_joined = {}  # room -> users known to be in it


def ensure_member(room, uid, ts):
    """People who left a group still sent messages in it: add them before their first message."""
    if uid == ME:
        return
    got = _joined.setdefault(room, set())
    if uid in got:
        return
    for path, who in ((f"/_matrix/client/v3/rooms/{q(room)}/invite", ME), (f"/_matrix/client/v3/rooms/{q(room)}/join", uid)):
        try:
            call("POST", path, {"user_id": uid} if who == ME else {}, as_user=who, params={"ts": ts})
        except urllib.error.HTTPError as e:
            if e.code != 403:
                raise
    got.add(uid)

def load_thread(folder):
    msgs, parts, title = [], [], ""
    for fn in sorted(os.listdir(folder)):
        if fn.startswith("message_") and fn.endswith(".json"):
            d = json.load(open(os.path.join(folder, fn)))
            msgs += d.get("messages", [])
            parts = [fix(p["name"]) for p in d.get("participants", [])]
            title = fix(d.get("title", ""))
    msgs.sort(key=lambda m: m["timestamp_ms"])
    return msgs, parts, title


def progress_get():
    try:
        return json.load(open(os.path.join(STATE, "progress.json")))
    except Exception:  # noqa: BLE001
        return {}


_progress = None
import threading
_lock = threading.Lock()


def progress_set(key, val):
    with _lock:
        _progress[key] = val
        tmp = os.path.join(STATE, "progress.json.tmp")
        with open(tmp, "w") as f:
            json.dump(_progress, f)
        os.replace(tmp, os.path.join(STATE, "progress.json"))


def import_thread(t, with_media):
    key = f"{t['folder']}/{t['thread']}"
    p = _progress.get(key) or {}
    if p.get("done"):
        return 0
    msgs, parts, title = load_thread(os.path.join(FB, "messages", t["folder"], t["thread"]))
    if t.get("cutoff"):
        msgs = [m for m in msgs if m["timestamp_ms"] < t["cutoff"]]
    msgs = [m for m in msgs if not m.get("is_unsent")]
    if not msgs:
        progress_set(key, {"done": True, "sent": 0})
        return 0
    others = [n for n in parts if norm(n) not in MY_NAMES]
    dm = len(others) == 1
    name = others[0] if dm else (title or ", ".join(others[:4]))
    room = p.get("room")
    if not room:
        users = list(dict.fromkeys(user_for(n) for n in others))  # "Facebook user" can appear many times
        first_ts = msgs[0]["timestamp_ms"]
        room = call("POST", "/_matrix/client/v3/createRoom", {
            "name": name, "preset": "private_chat", "is_direct": dm,
            "topic": "Messenger history from your Facebook download (read-only)",
            "initial_state": [
                {"type": "m.bridge", "state_key": "fit.simas.inbox/facebook-history", "content": {
                    "protocol": {"id": "facebook", "displayname": "Messenger"}, "com.beeper.room_type": "dm" if dm else "group"}},
                {"type": ARCHIVE, "state_key": "", "content": {
                    "source": "facebook", "thread": key, "participants": parts, "for_rooms": t.get("rooms") or []}},
            ],
            "creation_content": {"m.federate": False},
        }, params={"ts": str(first_ts)})["room_id"]
        p = {"room": room, "sent": 0, "members": False}
        progress_set(key, p)
    # members are added once, right after the room is created ("members": False until done).
    # (A resumed chat without the flag must NOT start over: that re-sent messages on 2 Dec.)
    if p.get("members") is False:
        # 1:1: the other person. Groups: nobody up front; people are added when they first write
        # (every message is checked against each member's notification rules, so 170 silent
        # members made big groups very slow). The full list stays in the archive state.
        users = list(dict.fromkeys(user_for(n) for n in others)) if dm else []
        first_ts = msgs[0]["timestamp_ms"]
        for u in users:
            try:
                call("POST", f"/_matrix/client/v3/rooms/{q(room)}/invite", {"user_id": u}, params={"ts": str(first_ts)})
            except urllib.error.HTTPError as e:
                if e.code != 403:  # already invited / in the room
                    raise
            try:
                call("POST", f"/_matrix/client/v3/rooms/{q(room)}/join", {}, as_user=u, params={"ts": str(first_ts)})
            except urllib.error.HTTPError as e:
                if e.code != 403:
                    raise
        _joined.setdefault(room, set()).update(users)
        p = {"room": room, "sent": p.get("sent", 0), "members": True}
        progress_set(key, p)
    sent = p.get("sent", 0)
    n = 0
    for i, m in enumerate(msgs):
        if i < sent:
            continue
        sender = user_for(fix(m.get("sender_name") or "")) if m.get("sender_name") else ME
        ts = str(m["timestamp_ms"])
        ensure_member(room, sender, ts)
        last_ev = None
        for j, c in enumerate(contents(m, with_media)):
            r = call("PUT", f"/_matrix/client/v3/rooms/{q(room)}/send/m.room.message/fbh-{hashlib.sha1(key.encode()).hexdigest()[:10]}-{i}-{j}",
                     c, as_user=sender, params={"ts": ts})
            last_ev = r.get("event_id")
            n += 1
        for rx in m.get("reactions") or []:
            if last_ev and rx.get("reaction") and rx.get("actor"):
                try:
                    ensure_member(room, user_for(fix(rx["actor"])), ts)
                    call("PUT", f"/_matrix/client/v3/rooms/{q(room)}/send/m.reaction/fbh-r-{last_ev[1:12]}-{hashlib.sha1(rx['actor'].encode()).hexdigest()[:6]}",
                         {"m.relates_to": {"rel_type": "m.annotation", "event_id": last_ev, "key": fix(rx["reaction"])}, **MARK},
                         as_user=user_for(fix(rx["actor"])), params={"ts": ts})
                except Exception:  # noqa: BLE001
                    pass
        if i % 50 == 0:
            progress_set(key, {"room": room, "sent": i + 1, "members": True})
    progress_set(key, {"room": room, "sent": len(msgs), "members": True, "done": True})
    return n


def ensure_quiet_rule():
    """Imported history must never notify or count as unread."""
    call("PUT", "/_matrix/client/v3/pushrules/global/override/fit.simas.inbox.archive-import",
         {"conditions": [{"kind": "event_match", "key": "content.inbox_archive", "pattern": "1"}], "actions": []})


def main():
    global _progress
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True, help="threads JSON from the matching step")
    ap.add_argument("--only", choices=["matched", "unmatched"])
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args()
    os.makedirs(STATE, exist_ok=True)
    _progress = progress_get()
    ensure_quiet_rule()
    plan = json.load(open(a.plan))
    if a.only == "matched":
        plan = [t for t in plan if t.get("rooms")]
    elif a.only == "unmatched":
        plan = [t for t in plan if not t.get("rooms")]
    plan.sort(key=lambda t: -t["last"])  # most recent chats first
    if a.limit:
        plan = plan[: a.limit]
    log(f"{len(plan)} chats to import")
    done = [0, 0]

    def one(t):
        try:
            n = import_thread(t, with_media=bool(t.get("rooms")))
        except Exception as e:  # noqa: BLE001
            log("chat failed:", t["thread"][:30], str(e)[:150])
            return
        done[0] += 1
        done[1] += n
        if done[0] % 20 == 0:
            log(f"{done[0]}/{len(plan)} chats, {done[1]} messages")

    with ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(one, plan))
    log(f"finished: {done[0]} chats, {done[1]} messages")


if __name__ == "__main__":
    sys.exit(main())
