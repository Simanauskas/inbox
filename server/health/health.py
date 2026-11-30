"""Are the bridges still logged in? A quiet answer for the app.

Every few minutes this asks each bridge (its provisioning API, /v3/whoami) how his login is
doing and writes the answer to global account data

    fit.simas.inbox.health = {"bridges": {net: {"ok", "state", "error"?, "since"}}, "checked"}

The app counts the ones that aren't ok into the red number on its Settings button.
Logged out / rejected credentials count at once; anything else (a dropped connection, the
bridge restarting or not answering) only once it has lasted GRACE, so blips stay quiet.

iMessage (BlueBubbles, the older mautrix-imessage) has no such API, so it isn't checked here.
"""
import json
import os
import re
import time
import urllib.parse
import urllib.request

HS = os.environ.get("HS", "http://synapse:8008")
USER = os.environ["USER_ID"]
TOKEN = re.search(r'^as_token:\s*"?([^"\s]+)"?', open(os.environ.get("AS_TOKEN_FILE", "/app/doublepuppet.yaml")).read(), re.M).group(1)
TYPE = "fit.simas.inbox.health"
EVERY = 300  # seconds between checks
GRACE = 15 * 60  # how long a non-fatal problem must last before it counts
FATAL = {"BAD_CREDENTIALS", "LOGGED_OUT"}  # his to fix: log in again
FINE = {"CONNECTED", "BACKFILLING"}
# bridges to check; one without a config (data/<net>/config.yaml, mounted read-only) is skipped
NETS = ["whatsapp", "telegram", "facebook", "instagram"]


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def q(s):
    return urllib.parse.quote(s, safe="")


def matrix(method, path, body=None):
    req = urllib.request.Request(f"{HS}{path}?user_id={q(USER)}", data=json.dumps(body).encode() if body is not None else None,
                                 method=method, headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"{}")


def bridge(net):
    """(provisioning base URL, shared secret) from the bridge's own config, or None."""
    path = f"/data/{net}/config.yaml"
    if not os.path.exists(path):
        return None
    s = open(path).read()
    sec = re.search(r'^provisioning:\s*\n(?:\s+#.*\n)*\s+shared_secret:\s*"?([^"\s]+)"?', s, re.M)
    port = re.search(r'^appservice:\s*\n(?:.*\n)*?\s+port:\s*(\d+)', s, re.M)
    if not sec or not port:
        return None
    return f"http://{net}:{port.group(1)}/_matrix/provision", sec.group(1)


def check(net):
    """→ (state, error): CONNECTED etc. as the bridge says, NO_LOGIN, or UNREACHABLE."""
    base, secret = bridge(net)
    req = urllib.request.Request(f"{base}/v3/whoami?user_id={q(USER)}", headers={"Authorization": f"Bearer {secret}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read() or b"{}")
    except Exception as e:  # noqa: BLE001
        return "UNREACHABLE", str(e)[:120]
    logins = d.get("logins") or []
    if not logins:
        return "NO_LOGIN", "Not logged in"
    worst = None
    for lg in logins:
        st = lg.get("state") or {}
        ev = st.get("state_event") or "UNKNOWN"
        if ev not in FINE and (worst is None or ev in FATAL):
            worst = (ev, st.get("message") or st.get("error") or "")
    return worst or ("CONNECTED", "")


def main():
    bad_since = {}  # net → when it first looked wrong
    last = None
    while True:
        now = time.time()
        out = {}
        for net in NETS:
            if bridge(net) is None:
                continue
            state, err = check(net)
            if state in FINE:
                bad_since.pop(net, None)
                out[net] = {"ok": True, "state": state}
                continue
            since = bad_since.setdefault(net, now)
            fatal = state in FATAL or state == "NO_LOGIN"
            ok = not fatal and now - since < GRACE
            out[net] = {"ok": ok, "state": state, "since": int(since * 1000), **({"error": err[:160]} if err else {})}
        summary = {n: (v["ok"], v["state"]) for n, v in out.items()}
        if summary != last:
            log("bridges:", ", ".join(f"{n} {s}{'' if ok else ' ✗'}" for n, (ok, s) in summary.items()))
        try:
            # written when something changed, and hourly anyway so "checked" shows it's alive
            if summary != last or int(now) % 3600 < EVERY:
                matrix("PUT", f"/_matrix/client/v3/user/{q(USER)}/account_data/{TYPE}", {"bridges": out, "checked": int(now * 1000)})
            last = summary
        except Exception as e:  # noqa: BLE001
            log("couldn't save:", str(e)[:120])
        time.sleep(EVERY)


if __name__ == "__main__":
    log("checking bridge logins every", EVERY, "s")
    main()
