"""Voice messages → text, so he can read them instead of listening.

Watches all his chats (as @s, through the double-puppet appservice). For every new voice
message (and any older one the app asks for), it downloads the audio, transcribes it here
on sky (the audio never leaves sky): Lithuanian with kmynas (local-ai's stt service), anything
else with Whisper (faster-whisper, large-v3-turbo, int8 on the CPU), then asks Claude to fix clearly misheard words (text only; his subscription, same token as
the reply suggestions). The result goes into room account data

    fit.simas.inbox.transcripts = {"t": {event_id: {"text", "lang", "raw"?, "at"}}, "requests": [...]}

which the app shows under the voice message and in the chat list. The app asks for older voice
messages by adding their event ids to "requests" (the "Transcribe" button).
"""
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HS = os.environ.get("HS", "http://synapse:8008")
USER = os.environ["USER_ID"]
MODEL = os.environ.get("WHISPER_MODEL", "large-v3-turbo")
THREADS = int(os.environ.get("WHISPER_THREADS", "4"))  # leave CPU for Synapse and the bridges
MAX_SECONDS = 600
# Lithuanian goes to kmynas, a Lithuanian model in local-ai's stt service on sky: half Whisper's
# mistakes, good punctuation, about a second instead of 20+. Whisper if it's down. Dictation is always
# his Lithuanian; a voice message is too unless Whisper is sure it's another language (see language()).
# Empty LOCAL_STT = Whisper only.
LOCAL_STT = os.environ.get("LOCAL_STT", "http://stt:8000/transcribe?model=kmynas")
SURE = 0.7  # Whisper's confidence needed to send a voice message past kmynas
LANG_MODEL = os.environ.get("LANG_MODEL", "base")  # a small Whisper only to tell the language: 0.5 s, turbo takes 7
SHORT = 5  # seconds; on shorter clips Whisper's language guess is wild (it called "Ir visi" English)
TOKEN = re.search(r'^as_token:\s*"?([^"\s]+)"?', open(os.environ.get("AS_TOKEN_FILE", "/app/doublepuppet.yaml")).read(), re.M).group(1)
TYPE = "fit.simas.inbox.transcripts"
# Dictation: he records, but sends text. The app uploads the recording (not as a message) and
# asks here, in global account data:
#   fit.simas.inbox.dictate = {"requests": [{"id", "mxc", "ms"}], "r": {id: {pending, progress, eta} | {text, lang} | {error}}}
DICTATE = "fit.simas.inbox.dictate"
DICTATE_KEEP = 10
KEEP = 300  # transcripts kept per chat
CLAUDE_DIR = os.environ.get("CLAUDE_DIR", "/opt/claude")

FILTER = {
    "presence": {"not_types": ["*"]},
    "account_data": {"types": [DICTATE]},
    "room": {
        "timeline": {"limit": 20, "types": ["m.room.message"]},
        "state": {"types": []},
        "ephemeral": {"not_types": ["*"]},
        "account_data": {"types": [TYPE]},
    },
}

# How Lithuanians write English words with a Lithuanian ending ("voice'as"): the recognizer
# hears them as Lithuanian-looking words ("voisas"); put them back the way he'd type them.
ENGLISH_IN_LT = (
    " In Lithuanian text, an English word used with a Lithuanian ending is written with the English word in its "
    "English spelling, an apostrophe, then the Lithuanian ending, all in Lithuanian quotation marks: „voice'as“, "
    "„voice'ą“, „meeting'e“, „deadline'ą“, „feedback'o“, „call'ą“, „update'ą“. The recognizer often writes these "
    "as Lithuanian-looking words (voisas, mitinge, dedlainą, fidbeko, kolą); restore them like that. Words "
    "Lithuanian has fully adopted stay ordinary Lithuanian without quotes (kompiuteris, feisbukas, OK)."
)

CLEANUP = (
    "You clean up automatic transcripts of voice messages, mostly Lithuanian, sometimes English. The "
    "speech recognizer mishears some words. Fix only words that are clearly misheard, using context and "
    "normal spoken Lithuanian (keep slang, casual tone, swear words and English words as said); fix "
    "obviously wrong word endings; add punctuation where it helps. Use correct Lithuanian spelling with "
    "diacritics. Do NOT add, remove or reorder content, do not summarize, do not translate. If unsure, keep "
    "the original word. Output only the corrected text."
) + ENGLISH_IN_LT


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def matrix(method, path, body=None, params=None, timeout=90):
    qs = urllib.parse.urlencode({"user_id": USER, **(params or {})})
    req = urllib.request.Request(f"{HS}{path}?{qs}", data=json.dumps(body).encode() if body is not None else None,
                                 method=method, headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def q(s):
    return urllib.parse.quote(s, safe="")


def download(mxc, dest):
    server, mid = mxc[6:].split("/", 1)
    req = urllib.request.Request(f"{HS}/_matrix/client/v1/media/download/{q(server)}/{q(mid)}?user_id={q(USER)}",
                                 headers={"Authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
        f.write(r.read())


def is_voice(ev, requested=False):
    c = ev.get("content") or {}
    if c.get("inbox_archive") == "1" and not requested:  # imported history: transcribed only on request
        return False
    if ev.get("type") != "m.room.message" or c.get("msgtype") != "m.audio" or not str(c.get("url", "")).startswith("mxc://"):
        return False
    dur = (c.get("info") or {}).get("duration") or 0
    return dur <= MAX_SECONDS * 1000  # voice notes and short audio; skip long recordings


# --- Claude clean-up (text only) ------------------------------------------------------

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
        v = sorted(os.listdir(CLAUDE_DIR), key=lambda x: [int(p) if p.isdigit() else 0 for p in re.split(r"[.-]", x)])
        return os.path.join(CLAUDE_DIR, v[-1]) if v else None
    except OSError:
        return None


DICTATION = (
    "You turn Simas's dictated message (automatic speech recognition, mostly Lithuanian, sometimes English) "
    "into the text message he would have typed himself, in the same language he spoke. Fix misheard words "
    "using context; use correct spelling with diacritics, proper punctuation and capital letters; remove filler "
    "words (ee, nu, žinai, tipo, um, like), repeated words and false starts; where he corrects himself, keep only "
    "the correction. Keep his meaning, his casual tone and wording, slang and names. Do not add anything (no "
    "greetings, sign-offs or explanations), do not summarize, do not translate. Output only the message text."
) + ENGLISH_IN_LT


def cleanup(text, system=CLEANUP, lo=0.5, hi=1.6):
    token = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")
    exe = claude_bin()
    if not token or not exe or len(text) < 3:
        return text
    env = {"PATH": "/usr/bin:/bin", "HOME": "/tmp/claude-home", "DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_OAUTH_TOKEN": token}
    try:
        r = run_seats([exe, "-p", "--model", os.environ.get("CLAUDE_MODEL", "sonnet"), "--tools", "", "--no-session-persistence",
                            "--system-prompt", system], input=text, capture_output=True, text=True, timeout=90, env=env)
        out = r.stdout.strip()
        # a clean-up never changes the length much; anything else is a refusal or a ramble
        if r.returncode == 0 and out and lo < len(out) / max(1, len(text)) < hi:
            return out
    except Exception as e:  # noqa: BLE001
        log("clean-up failed:", str(e)[:100])
    return text


# --- His words: names and words Whisper should know --------------------------------------
# From account data fit.simas.inbox.vocab = {"words": [...his own], "removed": [...],
# "edits": {word: {"count", "from": [...]}}} (the app learns "edits" from how he corrects his
# dictated messages; a correction seen twice counts), plus the names in his phone book and
# of the people he talks to (most talked-to first). Whisper gets a short list as hints
# (its prompt is small); Claude gets all of it, with the corrections.

VOCAB = "fit.simas.inbox.vocab"
LEARNED_AFTER = 2
_vocab = {"at": 0}


def media_json(pointer_type):
    try:
        p = matrix("GET", f"/_matrix/client/v3/user/{q(USER)}/account_data/{pointer_type}")
        server, mid = p["url"][6:].split("/", 1)
        req = urllib.request.Request(f"{HS}/_matrix/client/v1/media/download/{q(server)}/{q(mid)}?user_id={q(USER)}",
                                     headers={"Authorization": f"Bearer {TOKEN}"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except Exception:  # noqa: BLE001
        return None


def name_words(name):
    """'Rokas P. (tennis)' → ['Rokas']: real name words only."""
    name = re.sub(r"\(.*?\)|[0-9+@]", " ", name or "")
    return [w for w in re.findall(r"[^\W\d_][^\W\d_'’-]*(?:[-'’][^\W\d_]+)?", name) if len(w) >= 3 and w[0].isupper()]


def vocabulary():
    """{"mine", "learned", "fixes": {word: [heard as]}, "names": [ranked], "room_names": {room: [names]}} (10 min cache)."""
    if time.time() - _vocab["at"] < 600:
        return _vocab
    try:
        doc = matrix("GET", f"/_matrix/client/v3/user/{q(USER)}/account_data/{VOCAB}")
    except Exception:  # noqa: BLE001
        doc = {}
    removed = {w.lower() for w in doc.get("removed", [])}
    mine = [w for w in doc.get("words", []) if w.lower() not in removed]
    edits = {w: e for w, e in (doc.get("edits") or {}).items() if e.get("count", 0) >= LEARNED_AFTER and w.lower() not in removed}
    ranked, room_names = [], {}
    crm = media_json("fit.simas.inbox.crm") or {}
    for p in sorted((crm.get("people") or {}).values(), key=lambda p: -((p.get("stats") or {}).get("m365") or 0)):
        words = name_words(p.get("name"))
        ranked += words
        for room in p.get("rooms") or []:
            room_names.setdefault(room if isinstance(room, str) else room.get("id", ""), []).extend(words)
    contacts = media_json("fit.simas.inbox.contacts") or {}
    for c in (contacts.values() if isinstance(contacts, dict) else contacts):
        ranked += name_words(c.get("n") if isinstance(c, dict) else "")
    seen, names = set(), []
    for w in ranked:
        if w.lower() not in seen and w.lower() not in removed:
            seen.add(w.lower())
            names.append(w)
    _vocab.update(at=time.time(), mine=mine, learned=list(edits), fixes={w: e.get("from", [])[-3:] for w, e in edits.items()},
                  names=names, room_names=room_names)
    return _vocab


def hotwords(room=None):
    """Whisper hints: his words, learned words, who's speaking, then the people he talks to most."""
    v = vocabulary()
    out, seen = [], set()
    for w in v["mine"] + v["learned"] + v["room_names"].get(room, []) + v["names"]:
        if w.lower() not in seen:
            seen.add(w.lower())
            out.append(w)
        if len(out) >= 50:
            break
    return ", ".join(out) or None


def vocab_note(room=None):
    """For Claude: the words to spell right, and what Whisper tends to hear instead."""
    v = vocabulary()
    words = list(dict.fromkeys(v["mine"] + v["learned"] + v["room_names"].get(room, []) + v["names"][:400]))
    if not words:
        return ""
    note = (" Names and words he uses, for spelling only: " + ", ".join(words) + ". Use one of these only when the "
            "speech clearly says that very word (in any grammatical form); never put a different name in place of one "
            "that was said, and keep nicknames and unknown names as they were heard.")
    fixes = [f'"{", ".join(h)}" → "{w}"' for w, h in v["fixes"].items() if h]
    if fixes:
        note += " The recognizer has misheard these before: " + "; ".join(fixes) + "."
    return note


# --- Whisper ---------------------------------------------------------------------------

_model = None


def whisper():
    global _model
    if _model is None:
        from faster_whisper import WhisperModel
        t = time.time()
        _model = WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=THREADS, download_root="/models")
        log(f"Whisper {MODEL} loaded in {time.time() - t:.0f}s")
    return _model


def local_stt(path):
    """kmynas text for the recording, or None when the stt service isn't answering."""
    try:
        req = urllib.request.Request(LOCAL_STT, data=open(path, "rb").read(), method="POST",
                                     headers={"Content-Type": "application/octet-stream"})
        with urllib.request.urlopen(req, timeout=120) as r:
            d = json.loads(r.read())
        return (d.get("text") or "").strip(), d.get("audio_seconds")
    except Exception as e:  # noqa: BLE001
        log("local stt failed, using Whisper:", str(e)[:150])
        return None


_detector = None


def detector():
    global _detector
    if _detector is None:
        from faster_whisper import WhisperModel
        _detector = WhisperModel(LANG_MODEL, device="cpu", compute_type="int8", cpu_threads=THREADS, download_root="/models")
    return _detector


def language(path):
    """'lt', or the other language when Whisper is sure (SURE) the voice message isn't Lithuanian.
    His friends write in Lithuanian, so short clips and unsure guesses count as Lithuanian."""
    from faster_whisper import decode_audio
    a = decode_audio(path)
    if len(a) < SHORT * 16000:
        return "lt"
    lang, prob, _ = detector().detect_language(a, vad_filter=True)
    return lang if lang != "lt" and prob >= SURE else "lt"


CLEANUP_SECONDS = 12  # about how long Claude's clean-up takes
RATE = 0.5  # Whisper seconds per second of audio on sky, after the start-up (first guess; learned as it goes)
MIN_SECONDS = 20  # start-up: even a few-second message takes about this long on sky


def transcribe(ev, report=lambda pct, eta: None, dictation=False, room=None):
    """report(percent, seconds left) is called every few seconds while it works."""
    global RATE
    dur = ((ev["content"].get("info") or {}).get("duration") or 30000) / 1000
    report(2, MIN_SECONDS + dur * RATE + CLEANUP_SECONDS)
    # Whisper hands back text in 30-second pieces, so a short message gives no sign of
    # progress until it's done. A clock moves the line instead, from the start (download and
    # language detection included), against how long this usually takes (learned); real
    # progress from the pieces wins when it's further. It waits at 88 % rather than claim
    # to be done early.
    t = time.time()
    fast = bool(LOCAL_STT)
    expect = [(3 if dictation else 4) + dur * 0.1] if fast else [MIN_SECONDS + dur * RATE]
    real = [0.0]
    stop = threading.Event()

    def tick():
        while not stop.wait(3):
            spent = time.time() - t
            done = max(real[0], min(0.98, spent / expect[0]))
            left = max(2.0, expect[0] - spent) if real[0] < 0.02 else spent * (1 - done) / max(done, 0.02)
            report(min(88, max(2, int(done * 90))), left + CLEANUP_SECONDS)  # Whisper is the first 90 %

    ticker = threading.Thread(target=tick, daemon=True)
    ticker.start()
    try:
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "voice")
            download(ev["content"]["url"], path)
            try:
                hints = hotwords(room)
            except Exception:  # noqa: BLE001
                hints = None
            other = None if dictation or not fast else language(path)
            if other not in (None, "lt"):
                fast = False
            local = local_stt(path) if fast else None
            if local is not None:
                parts, lang = [local[0]], "lt"
                dur = local[1] or dur
            else:
                fast = False
                expect[0] = MIN_SECONDS + dur * RATE
                segs, info = whisper().transcribe(path, beam_size=5, vad_filter=True, hotwords=hints,
                                                  language=other if other not in (None, "lt") else None)
                lang = info.language
                if info.duration:
                    dur = info.duration
                    expect[0] = MIN_SECONDS + dur * RATE
                parts = []
                for seg in segs:
                    parts.append(seg.text.strip())
                    real[0] = max(0.02, min(0.98, seg.end / max(dur, 1)))
    finally:
        stop.set()
        ticker.join()
    raw = " ".join(parts).strip()
    heard = time.time() - t
    if dur > 3 and not fast:
        RATE = 0.7 * RATE + 0.3 * max(0.1, (heard - MIN_SECONDS) / dur)  # per second, after the start-up
    if not raw:
        return {"text": "", "lang": lang, "at": int(time.time() * 1000)}
    report(92, CLEANUP_SECONDS)
    # dictation may lose fillers and false starts, so it can come out much shorter
    try:
        note = vocab_note(room)
    except Exception:  # noqa: BLE001
        note = ""
    text = cleanup(raw, DICTATION + note, 0.3, 1.4) if dictation else cleanup(raw, CLEANUP + note)
    log(f"{'dictation' if dictation else 'voice message'} ({lang}, {'kmynas' if fast else 'Whisper'} {heard:.0f}s + clean-up) transcribed")
    out = {"text": text, "lang": lang, "at": int(time.time() * 1000)}
    if text != raw:
        out["raw"] = raw
    return out


# --- storage in room account data --------------------------------------------------------

def load(room):
    try:
        return matrix("GET", f"/_matrix/client/v3/user/{q(USER)}/rooms/{q(room)}/account_data/{TYPE}")
    except urllib.error.HTTPError:
        return {}


def save(room, doc):
    t = doc.get("t") or {}
    if len(t) > KEEP:
        doc["t"] = dict(sorted(t.items(), key=lambda kv: kv[1].get("at", 0))[-KEEP:])
    matrix("PUT", f"/_matrix/client/v3/user/{q(USER)}/rooms/{q(room)}/account_data/{TYPE}", doc)


def handle(room, ev, doc=None):
    doc = doc if doc is not None else load(room)
    doc.setdefault("t", {})
    if ev["event_id"] in doc["t"]:
        return doc
    eid = ev["event_id"]

    def report(pct, left):
        # the app shows a filling line: "Transcribing 45% · ~12 s left"
        now = int(time.time() * 1000)
        doc["t"][eid] = {"pending": True, "progress": int(pct), "eta": now + int(max(0, left) * 1000), "at": now}
        try:
            save(room, doc)
        except Exception:  # noqa: BLE001
            pass

    report(0, 0)
    try:
        doc["t"][eid] = transcribe(ev, report, room=room)
    except Exception as e:  # noqa: BLE001
        log("transcription failed:", str(e)[:150])
        doc["t"][ev["event_id"]] = {"error": "Couldn't transcribe this one", "at": int(time.time() * 1000)}
    doc["requests"] = [r for r in doc.get("requests", []) if r != ev["event_id"]]
    save(room, doc)
    return doc


def requested(room, doc):
    """Older voice messages the app asked for (the Transcribe / Transcribe again button)."""
    for eid in list(doc.get("requests", [])):
        cur = (doc.get("t") or {}).get(eid)
        if cur and not cur.get("redo") and (cur.get("text") is not None or cur.get("pending")):
            continue
        try:
            ev = matrix("GET", f"/_matrix/client/v3/rooms/{q(room)}/event/{q(eid)}")
        except Exception:  # noqa: BLE001
            doc["requests"] = [r for r in doc["requests"] if r != eid]
            continue
        if is_voice(ev, requested=True):
            (doc.setdefault("t", {})).pop(eid, None)
            doc = handle(room, ev, doc)


def dictate(doc):
    """His dictated messages: the recording → finished text, back in the same account data.
    Every save re-reads the latest copy and changes only this request's entry, so a request
    the app adds meanwhile (or an older copy from sync) never overwrites anything."""
    path = f"/_matrix/client/v3/user/{q(USER)}/account_data/{DICTATE}"

    def fresh():
        try:
            return matrix("GET", path)
        except Exception:  # noqa: BLE001
            return {}

    def put(rid, entry, finished):
        cur = fresh()
        cur.setdefault("r", {})[rid] = entry
        if finished:
            cur["requests"] = [x for x in cur.get("requests", []) if x.get("id") != rid]
        if len(cur["r"]) > DICTATE_KEEP:
            cur["r"] = dict(sorted(cur["r"].items(), key=lambda kv: kv[1].get("at", 0))[-DICTATE_KEEP:])
        matrix("PUT", path, cur)

    for req in fresh().get("requests", []) if doc.get("requests") else []:
        rid = req.get("id")
        state = (fresh().get("r") or {}).get(rid) or {}
        if not rid or state.get("text") is not None or state.get("error"):
            if rid:
                put(rid, state, True)
            continue

        def report(pct, left, rid=rid):
            now = int(time.time() * 1000)
            try:
                put(rid, {"pending": True, "progress": int(pct), "eta": now + int(max(0, left) * 1000), "at": now}, False)
            except Exception:  # noqa: BLE001
                pass

        ev = {"content": {"url": req.get("mxc", ""), "info": {"duration": req.get("ms") or 30000}}}
        try:
            out = transcribe(ev, report, dictation=True, room=req.get("room"))
            entry = {"text": out.get("text", ""), "lang": out.get("lang"), "at": int(time.time() * 1000)}
            log(f"dictation ({out.get('lang')}) written out")
        except Exception as e:  # noqa: BLE001
            log("dictation failed:", str(e)[:150])
            entry = {"error": "Couldn't write it out", "at": int(time.time() * 1000)}
        put(rid, entry, True)


def main():
    since = None
    while True:
        try:
            params = {"filter": json.dumps(FILTER), "timeout": "30000"}
            if since:
                params["since"] = since
            res = matrix("GET", "/_matrix/client/v3/sync", params=params)
            for ad in (res.get("account_data") or {}).get("events", []):
                if ad.get("type") == DICTATE and (ad.get("content") or {}).get("requests"):
                    dictate(ad["content"])  # he's waiting on these: before anything else
            for room, r in (res.get("rooms", {}).get("join") or {}).items():
                for ad in (r.get("account_data") or {}).get("events", []):
                    if ad.get("type") == TYPE and (ad.get("content") or {}).get("requests"):
                        requested(room, ad["content"])
                if since is None:
                    continue  # first sync: don't redo the whole history, only new ones from now
                for ev in (r.get("timeline") or {}).get("events", []):
                    if is_voice(ev):
                        handle(room, ev)
            since = res.get("next_batch", since)
        except Exception as e:  # noqa: BLE001
            log("sync failed:", str(e)[:150])
            time.sleep(10)


if __name__ == "__main__":
    whisper()  # load once at start
    detector()
    main()
