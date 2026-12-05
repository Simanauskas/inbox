#!/usr/bin/env python3
"""Reply suggestions for Inbox, written in his own style. Claude (his subscription, through
Claude Code) writes them, so the recent messages of that chat go to Claude; when Claude is
unavailable, EuroLLM-9B on sky (Ollama, local-ai) writes them and nothing leaves the server.
The memory of his past replies (embeddings with bge-m3) always stays on sky.

How it learns: a memory of real exchanges — what someone wrote, then what he answered —
kept in SQLite with an embedding per message. For each new message the most similar
past exchanges are shown to the model as examples, together with a style profile
(style.md, written once and refreshed by hand). Every reply he sends is added to the
memory, so suggestions keep getting closer to how he writes. Edited suggestions count
as what he actually sent.

  python suggest.py --backfill   build the memory from his chat history (once, slow)
  python suggest.py --loop       the service: watch new messages, write suggestions

Suggestions go to room account data `fit.simas.inbox.suggest`
{event_id, replies: [..], source, at} which the app shows above the message box.

Env: USER_ID, AS_TOKEN_FILE (double-puppet registration), HS, OLLAMA (http://ollama:11434),
MODEL (gemma3:4b), EMBED_MODEL (bge-m3), STATE (/state).
"""
import json, os, re, sqlite3, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
import numpy as np

HS = os.environ.get("HS", "http://synapse:8008")
USER = os.environ["USER_ID"]
OLLAMA = os.environ.get("OLLAMA", "http://ollama:11434")
MODEL = os.environ.get("MODEL", "gemma3:4b")
EMBED = os.environ.get("EMBED_MODEL", "bge-m3")
STATE = os.environ.get("STATE", "/state")
SUGGEST = "fit.simas.inbox.suggest"
PAIR_GAP = 6 * 3600 * 1000      # a reply counts if he answered within 6 h
FRESH = 15 * 60 * 1000          # only suggest for messages from the last 15 min
TOKEN = re.search(r'^as_token:\s*"?([^"\s]+)"?', open(os.environ.get("AS_TOKEN_FILE", "/app/doublepuppet.yaml")).read(), re.M).group(1)


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


# --- Matrix, as him (double-puppet appservice) ---------------------------------

def matrix(method, path, body=None, params=None, timeout=60):
    q = {"user_id": USER, **(params or {})}
    url = f"{HS}{path}{'&' if '?' in path else '?'}{urllib.parse.urlencode(q)}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def q(s):
    return urllib.parse.quote(s, safe="")


# --- Ollama --------------------------------------------------------------------

def ollama(path, body, timeout=300):
    req = urllib.request.Request(f"{OLLAMA}{path}", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def embed(texts):
    if not texts:
        return []
    out = ollama("/api/embed", {"model": EMBED, "input": texts, "keep_alive": "5m"})["embeddings"]
    v = np.asarray(out, dtype=np.float32)
    v /= np.linalg.norm(v, axis=1, keepdims=True) + 1e-9
    return list(v)


# --- memory --------------------------------------------------------------------

def db():
    os.makedirs(STATE, exist_ok=True)
    c = sqlite3.connect(os.path.join(STATE, "suggest.db"))
    c.execute("create table if not exists pairs (id integer primary key, room text, them text, me text, ts integer, emb blob, unique(room, ts))")
    c.execute("create table if not exists kv (k text primary key, v text)")
    c.execute("create table if not exists stats (event_id text primary key, room text, shown text, sent text, accepted integer, at integer)")
    return c


class Memory:
    def __init__(self, c):
        self.c = c
        self.load()

    def purge(self, rooms):
        bad = [rid for rid, t, m in self.c.execute("select id, them, me from pairs") if not ok_pair(t, m)]
        self.c.executemany("delete from pairs where id=?", [(i,) for i in bad])
        if rooms is not None:
            self.c.execute(f"delete from pairs where room not in ({','.join('?' * len(rooms))})", list(rooms))
        self.c.commit()
        self.load()

    def load(self):
        rows = self.c.execute("select room, them, me, emb from pairs where emb is not null").fetchall()
        self.rows = [(r, t, m) for r, t, m, _ in rows]
        self.mat = np.vstack([np.frombuffer(e, dtype=np.float32) for *_, e in rows]) if rows else np.zeros((0, 1024), np.float32)

    def add(self, room, them, me, ts):
        e = embed([them])[0]
        self.c.execute("insert or ignore into pairs (room, them, me, ts, emb) values (?,?,?,?,?)", (room, them, me, ts, e.tobytes()))
        self.c.commit()
        self.rows.append((room, them, me))
        self.mat = np.vstack([self.mat, e[None, :]]) if len(self.mat) else e[None, :]

    def similar(self, text, room, k=6):
        if not len(self.rows):
            return []
        e = embed([text])[0]
        s = self.mat @ e
        s = s + np.array([0.05 if r == room else 0 for r, _, _ in self.rows], dtype=np.float32)  # same person a bit first
        idx = np.argsort(-s)[: k * 3]
        out, seen = [], set()
        for i in idx:
            _, t, m = self.rows[i]
            if m.lower() in seen:
                continue
            seen.add(m.lower())
            out.append((float(s[i]), t, m))
            if len(out) == k:
                break
        return out


# --- which rooms / events ----------------------------------------------------------

def is_text(ev):
    c = ev.get("content") or {}
    return ev.get("type") == "m.room.message" and c.get("msgtype") in ("m.text", "m.emote") and isinstance(c.get("body"), str) \
        and not (c.get("m.relates_to") or {}).get("rel_type") == "m.replace" \
        and c.get("inbox_archive") != "1"  # old history imported from the Facebook download


# Never learn or suggest secrets or machine text: commands, keys, account numbers, passwords.
SENSITIVE = re.compile(
    r"(&&|\bsudo\b|\bdocker\b|\bcurl\b|\bssh-|\bgit\b|\bcreate-portal\b|matrix\.to/|```|\$ |"  # commands / bot talk
    r"\bLT\d{2}\s?\d{4}|\b[A-Z]{2}\d{2}[A-Z0-9]{12,30}\b|"                                  # IBANs
    r"\b(?=[A-Za-z0-9-]*\d)(?=[A-Za-z0-9-]*[A-Za-z])[A-Za-z0-9]{4,}-[A-Za-z0-9]{4,}-[A-Za-z0-9]{4,}\b|"  # generated passwords
    r"\b\d{12,}\b|password|slaptaž|pin kod)", re.I)
SELF_NAMES = {n.strip().lower() for n in os.environ.get("SELF_NAMES", "").split(",") if n.strip()}


def ok_pair(them, me):
    if not them or not me or len(me) > 300 or SENSITIVE.search(me) or SENSITIVE.search(them):
        return False
    if re.fullmatch(r"\s*https?://\S+\s*", me):  # just a link
        return False
    return True


EN_WORDS = {"the", "you", "is", "are", "and", "to", "of", "it", "for", "with", "this", "that", "can", "will",
            "what", "how", "i", "we", "have", "do", "not", "be", "on", "at", "your", "my", "me", "great", "thanks", "ok"}


LT_WORDS = {"ir", "kad", "tai", "nu", "joa", "nea", "galim", "aciu", "ačiū", "taip", "ne", "as", "aš", "tu", "jau", "dar",
            "labas", "gerai", "davai", "aisku", "kur", "kada", "kaip", "busiu", "būsiu", "rytoj", "ryt", "siandien",
            "šiandien", "nzn", "seni", "brol", "puiku", "zupa", "valio", "darom", "parasysiu", "tuomet", "bet", "su",
            "man", "tau", "mes", "jus", "jūs", "cia", "čia", "ten", "kas", "ka", "ką", "gal", "reik", "reikia", "labai"}


def looks_english(text):
    """English unless it has Lithuanian letters or common Lithuanian words (incl. his diacritic-free spelling)."""
    words = re.findall(r"[a-ząčęėįšųūž']+", text.lower())
    if not words or re.search(r"[ąčęėįšųūž]", text.lower()):
        return False
    if any(w in LT_WORDS for w in words):
        return False
    return sum(w in EN_WORDS for w in words) >= 1 or len(words) <= 3


# 3: automated messages (businesses, notifications) don't get suggestions
AUTOMATED = re.compile(r"unsubscribe|notification preferences|do not reply|neatsakykite|atsisakyti|verification code|patvirtinimo kodas|your code is|\bOTP\b", re.I)


def wants_reply(text):
    return bool(text) and len(text) <= 600 and not AUTOMATED.search(text)


def clean(body):
    lines = body.split("\n")
    while lines and lines[0].startswith(">"):  # quoted reply fallback
        lines.pop(0)
    return "\n".join(lines).strip()[:400]


def dm_rooms():
    """Bridged one-to-one chats: rooms marked dm by the bridge, or iMessage chats that aren't groups."""
    out = []
    for rid in matrix("GET", "/_matrix/client/v3/joined_rooms")["joined_rooms"]:
        try:
            st = matrix("GET", f"/_matrix/client/v3/rooms/{q(rid)}/state")
        except Exception:
            continue
        br = next((e["content"] for e in st if e["type"] == "m.bridge"), None)
        if not br:
            continue
        kind = br.get("com.beeper.room_type") or br.get("com.beeper.room_type.v2")
        im_group = (br.get("channel") or {}).get("fi.mau.imessage.is_group")
        if kind == "dm" or im_group is False:
            name = next((e["content"].get("name", "") for e in st if e["type"] == "m.room.name"), "")
            others = [e["content"].get("displayname", "") for e in st if e["type"] == "m.room.member"
                      and e["state_key"] != USER and "bot:" not in e["state_key"] and e["content"].get("membership") == "join"]
            if SELF_NAMES and ({name.lower()} | {o.lower() for o in others}) & SELF_NAMES:
                continue  # his chat with himself: notes, commands, secrets
            out.append(rid)
    return out


def pairs_from(events):
    """(them, me, ts) from a time-ordered list of text events: their message(s), then his reply."""
    out, them, me, them_ts, me_ts = [], [], [], 0, 0
    def flush():
        if them and me and me_ts - them_ts < PAIR_GAP and ok_pair("\n".join(them[-3:]), "\n".join(me[:3])):
            out.append(("\n".join(them[-3:]), "\n".join(me[:3]), me_ts))
    for ev in events:
        if not is_text(ev):
            continue
        body = clean(ev["content"]["body"])
        if not body:
            continue
        if ev["sender"] == USER:
            if them:
                me.append(body); me_ts = me_ts or ev["origin_server_ts"]
        else:
            if me:
                flush(); them, me, me_ts = [], [], 0
            them.append(body); them_ts = ev["origin_server_ts"]
    flush()
    return out


# --- suggestions -----------------------------------------------------------------

def style():
    try:
        return open(os.path.join(STATE, "style.md")).read()
    except FileNotFoundError:
        return "Short, friendly, casual. Same language as the other person (Lithuanian or English)."


def recent(room, limit=12):
    r = matrix("GET", f"/_matrix/client/v3/rooms/{q(room)}/messages", params={"dir": "b", "limit": str(limit * 2)})
    evs = [e for e in reversed(r.get("chunk", [])) if is_text(e)][-limit:]
    return evs



# --- Claude (his subscription, through Claude Code) -----------------------------------
# Writes the suggestions when a long-lived token from `claude setup-token` is in .env
# (SUGGEST_CLAUDE_TOKEN): far better Lithuanian than the small local model. The local
# model stays as the fallback (no token, Claude unreachable or over the plan's limit).

CLAUDE_DIR = os.environ.get("CLAUDE_DIR", "/opt/claude")  # the host's Claude Code versions, mounted
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "sonnet")
PEOPLE = "fit.simas.inbox.people"
_people = {"at": 0, "cfg": {}}


def run_seats(args, env, **kw):
    """Run the Claude CLI on his subscription seat; if that seat is at its usage limit, retry once on the
    fallback seat (CLAUDE_CODE_OAUTH_TOKEN_FALLBACK, a second account's subscription). Seats only: any API
    key is stripped, so this never bills pay-as-you-go."""
    toks = [t for t in (os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"), os.environ.get("CLAUDE_CODE_OAUTH_TOKEN_FALLBACK")) if t]
    r = None
    for i, t in enumerate(toks):
        e = {k: v for k, v in env.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL")}
        e["CLAUDE_CODE_OAUTH_TOKEN"] = t
        r = subprocess.run(args, env=e, **kw)
        if r.returncode != 0 and i + 1 < len(toks) and "limit" in (str(r.stderr or "") + str(r.stdout or "")).lower():
            print("claude: main seat at its limit, using the fallback seat", flush=True)
            continue
        break
    return r


def claude_bin():
    try:
        versions = sorted(os.listdir(CLAUDE_DIR), key=lambda v: [int(x) if x.isdigit() else 0 for x in re.split(r"[.-]", v)])
        return os.path.join(CLAUDE_DIR, versions[-1]) if versions else None
    except OSError:
        return None


def use_claude():
    return bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")) and claude_bin() is not None


def claude(system, user, timeout=60):
    env = {"PATH": "/usr/bin:/bin", "HOME": "/tmp/claude-home", "DISABLE_AUTOUPDATER": "1",
           "CLAUDE_CODE_OAUTH_TOKEN": os.environ["CLAUDE_CODE_OAUTH_TOKEN"]}
    r = run_seats([claude_bin(), "-p", "--model", CLAUDE_MODEL, "--tools", "", "--no-session-persistence",
                        "--system-prompt", system], input=user, capture_output=True, text=True, timeout=timeout, env=env)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "claude failed").strip()[:200])
    m = re.search(r"\{.*\}", r.stdout, re.S)
    return json.loads(m.group(0)) if m else {}


def person_note(room):
    """What he wrote about this person in Inbox (contact page → "About"), for the suggestions."""
    if time.time() - _people["at"] > 60:
        try:
            _people["cfg"] = matrix("GET", f"/_matrix/client/v3/user/{q(USER)}/account_data/{PEOPLE}")
        except Exception:
            pass
        _people["at"] = time.time()
        try:
            _people["learned"] = matrix("GET", f"/_matrix/client/v3/user/{q(USER)}/account_data/fit.simas.inbox.profiles").get("rooms", {})
        except Exception:
            pass
    learned = _people.get("learned") or {}
    for p in (_people["cfg"].get("people") or {}).values():
        if room in (p.get("rooms") or []):
            about = (p.get("about") or "").strip()[:300]
            if not about:  # what Claude learned from any of this person's chats
                notes = [learned[r]["note"] for r in p.get("rooms") or [] if learned.get(r, {}).get("note")]
                about = notes[0] if notes else ""
            return (p.get("name") or "").split(" ")[0] or None, about
    return None, (learned.get(room) or {}).get("note", "")


# --- Claude sign-in health: tell him before/when the token stops working ------------------
# `claude setup-token` tokens last a year and can't renew themselves (renewing needs him to
# sign in in a browser). So: a daily check, a status in account data the app shows, and a
# notification on his devices when it fails or is two weeks from its year.

STATUS = "fit.simas.inbox.status"
TOKEN_DAYS = 365
SYGNAL = os.environ.get("SYGNAL", "http://sygnal:5000/_matrix/push/v1/notify")
AUTH_ERR = re.compile(r"401|authenticat|expired|invalid.*token|oauth|log ?in", re.I)


def kv(c, k, v=None):
    if v is None:
        row = c.execute("select v from kv where k=?", (k,)).fetchone()
        return row[0] if row else None
    c.execute("insert or replace into kv values (?, ?)", (k, str(v)))
    c.commit()


def alert(c, kind, body, every_h=24):
    """A notification on all his devices (through Sygnal), at most once a day per kind."""
    last = float(kv(c, f"alert:{kind}") or 0)
    if time.time() - last < every_h * 3600:
        return
    try:
        devices = [{"app_id": p["app_id"], "pushkey": p["pushkey"], "data": p.get("data") or {}}
                   for p in matrix("GET", "/_matrix/client/v3/pushers").get("pushers", [])]
        if devices:
            body_json = {"notification": {"type": "fit.simas.inbox.alert", "sender_display_name": "Inbox", "event_id": f"$inbox-alert-{kind}",
                                          "content": {"msgtype": "m.text", "body": body}, "devices": devices}}
            req = urllib.request.Request(SYGNAL, data=json.dumps(body_json).encode(), headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=30).read()
        kv(c, f"alert:{kind}", time.time())
        log(f"alert sent: {kind}")
    except Exception as e:
        log("couldn't send the alert:", e)


def claude_status(c, ok, error=None):
    import hashlib
    if c is None:
        return
    token = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "")
    h = hashlib.sha256(token.encode()).hexdigest()[:16] if token else ""
    if h and kv(c, "claude_token") != h:  # a new token: its year starts now
        kv(c, "claude_token", h)
        kv(c, "claude_token_since", time.time())
    since = float(kv(c, "claude_token_since") or time.time())
    expires = since + TOKEN_DAYS * 86400
    # Only a refused sign-in is his to fix. A usage limit ("hit your 5-hour limit"), an overload
    # or a garbled answer passes on its own, so it doesn't count as the sign-in being broken.
    if not ok and not AUTH_ERR.search(error or ""):
        log("Claude hiccup, not a sign-in problem:", (error or "").strip()[:120])
        ok, error = True, None
    st = {"ok": ok, "error": (error or "")[:200], "checked": int(time.time() * 1000), "expires": int(expires * 1000), "configured": bool(token)}
    prev = getattr(claude_status, "last", None)
    if prev is None or prev["ok"] != ok or time.time() * 1000 - prev["checked"] > 6 * 3600_000:
        try:
            matrix("PUT", f"/_matrix/client/v3/user/{q(USER)}/account_data/{STATUS}", {"claude": st})
        except Exception:
            pass
        claude_status.last = st
    if token and not ok and AUTH_ERR.search(error or ""):
        alert(c, "claude_expired", "Claude sign-in for reply suggestions stopped working. Open Inbox → Settings to renew it (2 commands).")
    elif token and ok and expires - time.time() < 14 * 86400:
        days = max(0, int((expires - time.time()) / 86400))
        alert(c, "claude_expiring", f"Claude sign-in for reply suggestions runs out in about {days} days. Inbox → Settings shows how to renew.", every_h=72)


def claude_check(c):
    """Once a day: does the token still work? (A tiny request on the cheapest model.)"""
    if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") or claude_bin() is None:
        return
    if time.time() - float(kv(c, "claude_checked") or 0) < 86400:
        return
    kv(c, "claude_checked", time.time())
    env = {"PATH": "/usr/bin:/bin", "HOME": "/tmp/claude-home", "DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_OAUTH_TOKEN": os.environ["CLAUDE_CODE_OAUTH_TOKEN"]}
    try:
        r = subprocess.run([claude_bin(), "-p", "--model", "haiku", "--tools", "", "--no-session-persistence", "Reply with: ok"],
                           capture_output=True, text=True, timeout=60, env=env)
        err = None if r.returncode == 0 else (r.stderr or r.stdout)
        if err and not AUTH_ERR.search(err):
            kv(c, "claude_checked", time.time() - 86400 + 3600)  # a passing limit: look again in an hour
        claude_status(c, r.returncode == 0, err)
    except Exception as e:
        kv(c, "claude_checked", time.time() - 86400 + 3600)
        claude_status(c, False, str(e))


# --- Who people are to him, learned from the chats (Claude) -------------------------------
# A short note per chat: who they likely are to Simas, the language, how he writes to them,
# and a category (for grouping later). Used by the reply suggestions when he hasn't written
# an "About" note himself. Stored as account data so the app can show it.

PROFILES = "fit.simas.inbox.profiles"
CATEGORIES = ["partner", "family", "close friend", "friend", "tennis", "sport", "work", "client", "service", "other"]


def profile_for(room):
    evs = recent(room, 80)
    mine = sum(e["sender"] == USER for e in evs)
    if mine < 5 or len(evs) - mine < 5:
        return None
    name = person_note(room)[0] or room_name(room)
    lines = [f"{'Simas' if e['sender'] == USER else name}: {clean(e['content']['body'])[:200]}" for e in evs]
    system = (
        f"You read recent messages between Simas and {name} to help write replies as Simas later. "
        f"In one or two short lines (max 200 characters) describe: who {name} most likely is to Simas, the language they "
        "use together, and how Simas writes to them (tone, length, nicknames, emoji). Facts only from the messages; "
        "no private details like addresses, numbers or health. "
        f"Also pick one category from: {', '.join(CATEGORIES)}. "
        'Output only JSON: {"category": "...", "note": "..."}'
    )
    out = claude(system, "\n".join(lines), timeout=90)
    cat = out.get("category") if out.get("category") in CATEGORIES else "other"
    note = str(out.get("note") or "").strip()[:240]
    return {"category": cat, "note": note, "at": int(time.time() * 1000)} if note else None


def profiles(c, limit=60, max_new=None, stale_days=30):
    """Notes for the people he talks with most (by learned exchanges, most recent first)."""
    if not use_claude():
        return 0
    try:
        cur = matrix("GET", f"/_matrix/client/v3/user/{q(USER)}/account_data/{PROFILES}").get("rooms", {})
    except Exception:
        cur = {}
    dms = set(dm_rooms())
    rows = c.execute("select room, count(*) n, max(ts) t from pairs group by room having n >= 5 order by t desc").fetchall()
    todo = [r for r, n, t in rows if r in dms and time.time() * 1000 - (cur.get(r, {}).get("at") or 0) > stale_days * 86400_000][:limit]
    done = 0
    for room in todo[: max_new or len(todo)]:
        try:
            p = profile_for(room)
            claude_status(c, True)
        except Exception as e:
            log("profile failed:", str(e)[:120])
            claude_status(c, False, str(e))
            break
        if p:
            cur[room] = p
            done += 1
            matrix("PUT", f"/_matrix/client/v3/user/{q(USER)}/account_data/{PROFILES}", {"rooms": cur})
            log(f"profile {done}/{len(todo)}: {p['category']}")
    return done


def suggest_claude(room, convo, examples):
    first, about = person_note(room)
    name = first or room_name(room)
    lines = [f"{'Simas' if e['sender'] == USER else name}: {clean(e['content']['body'])[:300]}" for e in convo[-12:]]
    ex = "\n".join(f"{name}: {t[:150]}\nSimas: {m[:120]}" for _, t, m in examples[:4])
    system = (
        "You suggest replies Simas could send next in a private chat. Write exactly like him.\n\n"
        f"How Simas writes:\n{style()}\n\n"
        + (f"About {name}: {about}\n\n" if about else "")
        + (f"Some of his real past replies to similar messages (for tone; reuse one only if it truly fits):\n{ex}\n\n" if ex else "")
        + f"Understand what {name}'s last message means and what they would want back, then write three different replies:\n"
        "1. a natural, direct response to it\n2. a relevant follow-up question\n3. an offer to do something, or a next step\n"
        "Write in Lithuanian or English, whichever the conversation is in. Always use correct spelling: Lithuanian "
        "WITH all diacritics (ą č ę ė į š ų ū ž: \"atvažiuoju\", \"ačiū\", \"būsiu\", never \"atvaziuoju\"), even though "
        "Simas often types without them; proper English spelling. Keep his tone, length and emoji. "
        "Keep them as short as Simas writes. Don't repeat what Simas already said, "
        "and never invent facts (times, places, prices, plans) that aren't in the conversation.\n"
        'Output only JSON: {"replies": ["...", "...", "..."]}'
    )
    out = claude(system, "Conversation (oldest first):\n" + "\n".join(lines))
    return [x.strip() for x in out.get("replies", []) if isinstance(x, str) and x.strip()][:3]


def suggest(mem, room, ev):
    convo = recent(room)
    their = clean(ev["content"]["body"])
    # the conversation's language: its last few real sentences (one-word "Okaay" says nothing)
    texts = [clean(e["content"]["body"]) for e in convo[-6:]]
    longer = [x for x in texts if len(re.findall(r"\w+", x)) > 3] or texts
    english = sum(looks_english(x) for x in longer) * 2 > len(longer)
    examples = mem.similar(their, room, k=12)
    # examples in the same language as their message, so the model answers in that language
    same = [x for x in examples if looks_english(x[1]) == english]
    examples = (same or examples)[:6]
    if use_claude():
        t = time.time()
        try:
            replies = [x for x in dict.fromkeys(suggest_claude(room, convo, examples)) if not SENSITIVE.search(x)][:3]
            claude_status(DBC, True)
            if replies:
                log(f"suggested with Claude in {time.time() - t:.0f}s for {room[:10]}: {len(replies)} replies")
                return replies
        except Exception as e:
            log(f"Claude unavailable ({str(e)[:120]}), using the local model")
            claude_status(DBC, False, str(e))
    lines = [f"{'Simas' if e['sender'] == USER else 'Them'}: {clean(e['content']['body'])[:200]}" for e in convo[-8:]]
    ex = "\n".join(f"Them: {t[:150]}\nSimas: {m[:120]}" for _, t, m in examples[:5])
    lang = "English" if english else "Lithuanian with correct diacritics (ą č ę ė į š ų ū ž)"
    system = (
        "You write reply suggestions for Simas to send in a chat. Match his style exactly: "
        "his language choice, length, spelling, punctuation and emoji habits.\n\n"
        f"How Simas writes:\n{style()}\n\n"
        f"How he actually replied to similar messages before:\n{ex}\n\n"
        f"Write the replies in {lang}, the language of their last message.\n"
        "Reply with JSON {\"replies\": [three short, different messages Simas could send next]}: "
        "usually one that agrees/confirms, one that declines or proposes an alternative, and one that asks "
        "a short follow-up — only when that fits the conversation. Write as Simas, never explain."
    )
    user = "Conversation (oldest first):\n" + "\n".join(lines) + f"\n\nSimas's next message options, in {'English' if english else 'Lithuanian'}:"
    t = time.time()

    def ask(sys_prompt):
        r = ollama("/api/chat", {"model": MODEL, "stream": False, "format": "json", "keep_alive": "1m",
                                 "options": {"temperature": 0.6, "num_predict": 120, "num_ctx": 2048},
                                 "messages": [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user}]})
        try:
            return [x.strip() for x in json.loads(r["message"]["content"]).get("replies", []) if isinstance(x, str) and x.strip()]
        except Exception:
            return []

    if english:
        # the Lithuanian profile and examples pull a small model back to Lithuanian, so English
        # conversations get their own short prompt with only his English replies as examples
        en_ex = "\n".join(f"Them: {t[:150]}\nSimas: {m[:120]}" for _, t, m in examples if looks_english(m))
        system = ("You write reply suggestions for Simas in an English chat. He writes English short and casual, "
                  "no long explanations, sometimes one emoji (👍🙏😄). Examples: \"cool\", \"Great, your office then?\", "
                  "\"sounds good, let's do it\", \"thanks!\".\n"
                  + (f"How he replied in English before:\n{en_ex}\n" if en_ex else "")
                  + "Reply with JSON {\"replies\": [exactly three short, different messages Simas could send next]}: "
                  "one agreeing, one with a short follow-up or question, one alternative. Write as Simas, never explain.")
    replies = ask(system)
    if english and sum(looks_english(x) or len(x) < 4 for x in replies) < 2:
        # small models drift to his main language: ask once more, firmly, and keep only English
        replies = [x for x in ask("IMPORTANT: the conversation is in English. Answer ONLY in English, short and casual "
                                  "like Simas writes in English (e.g. \"sounds good\", \"great, thanks!\", \"cool, let's do it\").\n\n" + system)
                   if looks_english(x) or len(x) < 4]
    # his own earlier answer to almost the same message goes first
    if examples and examples[0][0] > 0.9 and len(their) >= 12 and len(examples[0][2]) <= 80 and examples[0][2] not in replies:
        replies.insert(0, examples[0][2])
    replies = [x for x in dict.fromkeys(replies) if not SENSITIVE.search(x)][:3]
    log(f"suggested in {time.time() - t:.0f}s for {room[:10]}: {len(replies)} replies, best match {examples[0][0]:.2f}" if examples else f"suggested for {room[:10]}")
    return replies


# --- plans agreed in a chat -> "Add to calendar" -------------------------------------

PLAN = "fit.simas.inbox.plan"
TIMEISH = re.compile(
    r"\b([01]?\d|2[0-3])[:.][0-5]\d\b|\b([01]?\d|2[0-3])\s?(val|h)\b|\b(rytoj|ryt|poryt|siandien|šiandien|vakare|"
    r"pirmad|antrad|treciad|trečiad|ketvirtad|penktad|sestad|šeštad|sekmad|savaitgal|"
    r"tomorrow|today|tonight|monday|tuesday|wednesday|thursday|friday|saturday|sunday|weekend)", re.I)
AGREED = re.compile(r"\b(darom|davai|tinka|sutarta|galim|susitariam|iki|ok|okay|taip|joa|puiku|deal|sounds good|see you|let'?s do it|perfect|great)\b|👍|🤝|🤙", re.I)
LT_DAYS = ["pirmadienis", "antradienis", "treciadienis", "ketvirtadienis", "penktadienis", "sestadienis", "sekmadienis"]


def local_now():
    from zoneinfo import ZoneInfo
    import datetime as dt
    return dt.datetime.now(ZoneInfo("Europe/Vilnius"))


def detect_plan(c, room, convo, name):
    """A meeting both sides agreed on in the last messages: {title, start 'YYYY-MM-DDTHH:MM', minutes, place}."""
    import datetime as dt
    texts = [clean(e["content"]["body"]) for e in convo[-8:]]
    if not any(TIMEISH.search(t) for t in texts[-6:]) or not any(AGREED.search(t) for t in texts[-3:]):
        return None
    now = local_now()
    from zoneinfo import ZoneInfo
    longer = [x for x in texts if len(re.findall(r"\w+", x)) > 3] or texts
    english = sum(looks_english(x) for x in longer) * 2 > len(longer)
    lines = []
    for e in convo[-10:]:
        when = dt.datetime.fromtimestamp(e["origin_server_ts"] / 1000, ZoneInfo("Europe/Vilnius")).strftime("%a %Y-%m-%d %H:%M")
        lines.append(f"[{when}] {'Simas' if e['sender'] == USER else name}: {clean(e['content']['body'])[:200]}")
    system = (
        f"Today is {now.strftime('%A %Y-%m-%d %H:%M')} ({LT_DAYS[now.weekday()]}) in Vilnius. "
        "Decide whether Simas and the other person have AGREED on a specific meeting or activity in these messages "
        "(both confirmed it; a question alone is not agreement). If yes, give its absolute date and start time "
        "(resolve 'rytoj', 'ketvirtadieni', 'tomorrow', etc. from today's date). "
        f"Reply with JSON {{\"agreed\": true|false, \"title\": short title in {'English' if english else 'Lithuanian'} naming the activity "
        f"and \"{name}\" (e.g. {'\"Lunch with Peter\", \"Tennis with Jonas\"' if english else '\"Tenisas su Jonu\", \"Pietus su Petru\"'}), \"date\": \"YYYY-MM-DD\", \"time\": \"HH:MM\", "
        "\"minutes\": expected length (tennis 90, lunch/coffee 60, call 30), \"place\": place if mentioned else \"\"}}."
    )
    # Claude (his subscription) reads it; the small local model only if Claude isn't set up
    try:
        if use_claude():
            d = claude(system + " Output only the JSON.", "\n".join(lines), timeout=60)
            claude_status(DBC, True)
        else:
            r = ollama("/api/chat", {"model": MODEL, "stream": False, "format": "json", "keep_alive": "1m",
                                     "options": {"temperature": 0, "num_predict": 120, "num_ctx": 2048},
                                     "messages": [{"role": "system", "content": system}, {"role": "user", "content": "\n".join(lines)}]})
            d = json.loads(r["message"]["content"])
    except Exception as e:
        log("plan check failed:", str(e)[:120])
        return None
    if d.get("agreed") is not True:
        return None
    try:
        start = dt.datetime.strptime(f"{d['date']} {d['time']}", "%Y-%m-%d %H:%M")
    except Exception:
        return None
    naive_now = now.replace(tzinfo=None)
    if not (naive_now - dt.timedelta(hours=1) < start < naive_now + dt.timedelta(days=60)):
        return None
    key = f"{room}|{start.isoformat()}"
    if c.execute("select 1 from kv where k=?", ("plan:" + key,)).fetchone():
        return None  # already offered
    c.execute("insert or replace into kv values (?, ?)", ("plan:" + key, str(int(time.time()))))
    c.commit()
    minutes = d.get("minutes") if isinstance(d.get("minutes"), int) and 15 <= d.get("minutes") <= 480 else 60
    return {"title": str(d.get("title") or f"{name}")[:80], "start": start.strftime("%Y-%m-%dT%H:%M"), "minutes": minutes,
            "place": str(d.get("place") or "")[:80], "event_id": convo[-1]["event_id"], "status": "new", "at": int(time.time() * 1000)}


def room_name(room):
    try:
        st = matrix("GET", f"/_matrix/client/v3/rooms/{q(room)}/state")
    except Exception:
        return "them"
    name = next((e["content"].get("name") for e in st if e["type"] == "m.room.name" and e["content"].get("name")), None)
    if not name:
        name = next((e["content"].get("displayname") for e in st if e["type"] == "m.room.member" and e["state_key"] != USER
                     and "bot:" not in e["state_key"] and e["content"].get("displayname")), "them")
    return re.sub(r"\s*\((WA|WhatsApp|FB|IG|Telegram|iMessage|SMS)\)\s*$", "", name).split(" ")[0]


def put_suggestions(room, ev, replies):
    matrix("PUT", f"/_matrix/client/v3/user/{q(USER)}/rooms/{q(room)}/account_data/{SUGGEST}",
           {"event_id": ev["event_id"], "replies": replies, "at": int(time.time() * 1000), "model": MODEL})


# --- modes -----------------------------------------------------------------------

def backfill(per_room=1500):
    c = db()
    mem = Memory(c)
    rooms = dm_rooms()
    log(f"backfill: {len(rooms)} one-to-one chats")
    total = 0
    for n, rid in enumerate(rooms, 1):
        events, frm = [], None
        while len(events) < per_room:
            try:
                r = matrix("GET", f"/_matrix/client/v3/rooms/{q(rid)}/messages", params={"dir": "b", "limit": "500", **({"from": frm} if frm else {})})
            except Exception as e:
                log("skip", rid[:12], e); break
            events += r.get("chunk", [])
            frm = r.get("end")
            if not frm or not r.get("chunk"):
                break
        events.sort(key=lambda e: e.get("origin_server_ts", 0))
        ps = pairs_from(events)
        new = [p for p in ps if not c.execute("select 1 from pairs where room=? and ts=?", (rid, p[2])).fetchone()]
        for i in range(0, len(new), 32):
            batch = new[i:i + 32]
            for (them, me, ts), e in zip(batch, embed([b[0] for b in batch])):
                c.execute("insert or ignore into pairs (room, them, me, ts, emb) values (?,?,?,?,?)", (rid, them, me, ts, e.tobytes()))
            c.commit()
        total += len(new)
        if n % 25 == 0 or n == len(rooms):
            log(f"backfill: {n}/{len(rooms)} chats, {total} exchanges")
    log(f"backfill done: {c.execute('select count(*) from pairs').fetchone()[0]} exchanges in memory")


DBC = None  # the service's database connection (for status and alerts)


def loop():
    c = db()
    global DBC
    DBC = c
    prof_at = 0
    mem = Memory(c)
    log(f"memory: {len(mem.rows)} exchanges; model {MODEL}")
    dms = set(dm_rooms())
    dms_at = time.time()
    mem.purge(dms)
    log(f"memory after cleanup: {len(mem.rows)} exchanges")
    last_in = {}       # room -> (their text, ts) waiting for his reply
    shown = {}         # room -> (event_id, replies)
    flt = json.dumps({"room": {"timeline": {"limit": 30}, "state": {"types": []}, "ephemeral": {"types": []}, "account_data": {"types": []}},
                      "presence": {"types": []}, "account_data": {"types": []}})
    since = (c.execute("select v from kv where k='since'").fetchone() or [None])[0]
    if not since:
        since = matrix("GET", "/_matrix/client/v3/sync", params={"filter": flt, "timeout": "0"}, timeout=300)["next_batch"]
    while True:
        try:
            if time.time() - dms_at > 3600:
                dms, dms_at = set(dm_rooms()), time.time()
            claude_check(c)
            if time.time() - prof_at > 86400:  # keep the notes fresh: a few a day
                prof_at = time.time()
                try:
                    profiles(c, limit=60, max_new=5)
                except Exception as e:
                    log("profiles failed:", e)
            r = matrix("GET", "/_matrix/client/v3/sync", params={"filter": flt, "since": since, "timeout": "30000"}, timeout=90)
            since = r["next_batch"]
            c.execute("insert or replace into kv values ('since', ?)", (since,)); c.commit()
            for rid, room in (r.get("rooms", {}).get("join") or {}).items():
                if rid not in dms:
                    continue
                evs = [e for e in room.get("timeline", {}).get("events", []) if is_text(e)]
                for ev in evs:
                    body = clean(ev["content"]["body"])
                    if ev["sender"] == USER:
                        # learning: what he actually sent after their message
                        if rid in last_in and body:
                            them, ts = last_in.pop(rid)
                            if ev["origin_server_ts"] - ts < PAIR_GAP and ok_pair(them, body):
                                mem.add(rid, them, body, ev["origin_server_ts"])
                                if rid in shown:
                                    eid, rep = shown.pop(rid)
                                    c.execute("insert or replace into stats values (?,?,?,?,?,?)", (eid, rid, json.dumps(rep), body, int(body in rep), int(time.time())))
                                    c.commit()
                    else:
                        prev = last_in.get(rid)
                        last_in[rid] = ((prev[0] + "\n" + body) if prev and ev["origin_server_ts"] - prev[1] < 600_000 else body, ev["origin_server_ts"])
                if evs and time.time() * 1000 - evs[-1]["origin_server_ts"] < FRESH:
                    try:
                        plan = detect_plan(c, rid, recent(rid, 10), room_name(rid))
                        if plan:
                            matrix("PUT", f"/_matrix/client/v3/user/{q(USER)}/rooms/{q(rid)}/account_data/{PLAN}", plan)
                            log(f"plan found in {rid[:10]}: {plan['start']}")
                    except Exception as e:
                        log("plan check failed:", e)
                fresh = [e for e in evs if e["sender"] != USER and time.time() * 1000 - e["origin_server_ts"] < FRESH]
                if fresh and (not evs or evs[-1]["sender"] != USER) and wants_reply(clean(fresh[-1]["content"]["body"])):
                    ev = fresh[-1]
                    try:
                        replies = suggest(mem, rid, ev)
                        if replies:
                            put_suggestions(rid, ev, replies)
                            shown[rid] = (ev["event_id"], replies)
                    except Exception as e:
                        log("suggest failed:", e)
        except Exception as e:
            log("error:", e)
            time.sleep(10)


if __name__ == "__main__":
    if "--backfill" in sys.argv:
        backfill()
    if "--profiles" in sys.argv:
        c = db()
        DBC = c
        n = int(sys.argv[sys.argv.index("--profiles") + 1]) if len(sys.argv) > sys.argv.index("--profiles") + 1 else 60
        log(f"learned notes for {profiles(c, limit=n)} people")
    if "--loop" in sys.argv:
        loop()
