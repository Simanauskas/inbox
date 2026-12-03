#!/usr/bin/env python3
"""Daily: has the Mac-free iMessage fix landed? If so, Donna tells him in her chat.

Since 28 Nov 2026 Apple refuses rustpush's device activation (albert.apple.com:
SIGNATURE_VERIFICATION_FAILED), so iMessage still needs the MacBook Air. This reads new commits
and releases of the two projects that can fix it, and when one mentions activation / albert /
FairPlay, Donna posts it once in her chat with the links. Then: rebuild (./build-imessage2.sh,
~30 min) and log in again. See the simas-inbox skill, "Open items".

    cron: 23 9 * * *  cd /root/projects/inbox/server && python3 imessage2-watch.py >> data/imessage2-watch.log 2>&1
    python3 imessage2-watch.py --test   # Donna posts a test message; nothing else changes
"""
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.parse
import urllib.request

# each project, and the version to compare from at the first run: the bridge as built on 28 Nov,
# rustpush as it stood that day. After that, from the version seen at the last check, so commits
# merged in from older branches count too (a date filter would miss them).
REPOS = {"jasonlaguidice/imessage": "595ce7e", "OpenBubbles/rustpush": "until:2026-11-28T00:00:00Z"}
SINCE = "2026-11-28T00:00:00Z"  # releases published after the day it broke
FIX = re.compile(r"activat|albert|fairplay|fair play|signature.?verif|legacy cert|device cert", re.I)
HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "data", "imessage2-watch.json")
DONNA = "/root/projects/donna"
HS = "http://127.0.0.1:8008"


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def gh(path):
    return json.loads(subprocess.run(["gh", "api", path], capture_output=True, text=True, check=True, timeout=60).stdout)


def donna_says(text):
    token = next(l.split("=", 1)[1].strip().strip('"') for l in open(f"{DONNA}/.env") if l.startswith("BOT_TOKEN="))
    room = json.load(open(f"{DONNA}/data/donna.json"))["room"]
    txn = f"watch{int(time.time() * 1000)}{secrets.token_hex(3)}"
    req = urllib.request.Request(f"{HS}/_matrix/client/v3/rooms/{urllib.parse.quote(room, safe='')}/send/m.room.message/{txn}",
                                 data=json.dumps({"msgtype": "m.text", "body": text}).encode(), method="PUT",
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=30).read()


def main():
    if "--test" in sys.argv:
        donna_says("Test: this is where I'll tell you when the Mac-free iMessage fix is out. Nothing to do now.")
        return log("test message sent")
    try:
        state = json.load(open(STATE))
    except Exception:  # noqa: BLE001
        state = {}
    seen = set(state.get("seen", []))
    heads = state.setdefault("heads", {})
    found = []
    for repo, first in REPOS.items():
        base = heads.get(repo) or first
        if base.startswith("until:"):
            base = gh(f"repos/{repo}/commits?until={base[6:]}&per_page=1")[0]["sha"]
        cmp = gh(f"repos/{repo}/compare/{base}...HEAD")
        for c in cmp["commits"]:
            msg = c["commit"]["message"]
            if c["sha"] not in seen and FIX.search(msg):
                found.append((c["sha"], f"{repo}: {msg.splitlines()[0][:120]}\n{c['html_url']}"))
        if cmp["commits"]:
            heads[repo] = cmp["commits"][-1]["sha"]
        elif repo not in heads:
            heads[repo] = base
        for r in gh(f"repos/{repo}/releases?per_page=20"):
            text = f"{r.get('name') or ''}\n{r.get('body') or ''}"
            key = f"release:{r['id']}"
            if r.get("published_at", "") >= SINCE and key not in seen and FIX.search(text):
                found.append((key, f"{repo} release {r.get('tag_name')}: {(r.get('name') or '')[:100]}\n{r['html_url']}"))
    if found:
        donna_says("The Mac-free iMessage fix may be out (Apple's device activation, the thing that blocked it on 28 Nov):\n\n"
                   + "\n\n".join(t for _, t in found)
                   + "\n\nIf it looks right, ask a Claude session on sky to rebuild the iMessage bridge (build-imessage2.sh, "
                     "about 30 min), then log in once. After that the MacBook Air can retire.")
    state["seen"] = sorted(seen | {k for k, _ in found})
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump(state, open(STATE, "w"), indent=1)  # saved only after Donna got through, so nothing is lost
    log(f"checked {len(REPOS)} repos: {len(found)} new possible fix(es)" + (" - Donna told him" if found else ""))


if __name__ == "__main__":
    main()
