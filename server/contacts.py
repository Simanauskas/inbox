#!/usr/bin/env python3
"""Your phone book for the Inbox app — read from iCloud (CardDAV), with
BlueBubbles on the Mac as a fallback — and contact-card changes you confirm in
the app, written back to iCloud.

Runs as the `contacts` service (docker compose; psycopg for the bridges' databases):
  - listens to Matrix /sync: a contact request from the app (`fit.simas.inbox.contact_requests`,
    "Save to iCloud") is carried out at once, outcomes in `fit.simas.inbox.contact_results`;
    a new chat, or people combined in the app, gets its card linked at once;
  - every 10 minutes: fetch contacts (repairing links an iPhone edit dropped), store them as a
    private JSON file in your Matrix media and point account data `fit.simas.inbox.contacts` at
    it (only when something changed);
  - once a day: a full link pass over every chat, as a safety net.
  Links: each card gets the person's chat accounts (X-INBOX-ID) and profiles that open the apps
  (Facebook, Instagram, WhatsApp, Telegram); see link_pass.

  python contacts.py --loop             the service
  python contacts.py --once             one refresh (+ pending requests), then exit
  python contacts.py --link [--dry-run] one full link pass

Env: ICLOUD_USER + ICLOUD_APP_PASSWORD (app-specific password) for iCloud;
ICLOUD_CARDDAV_URL (default https://contacts.icloud.com/); BLUEBUBBLES_URL +
BLUEBUBBLES_PASSWORD as fallback; USER_ID; AS_TOKEN or AS_TOKEN_FILE (the
double-puppet appservice registration, which may act as you); HS; STATE; PG_USER +
PG_PASSWORD (read-only database user for Instagram usernames and WhatsApp numbers).
"""
import base64, hashlib, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request, uuid
import xml.etree.ElementTree as ET

HS = os.environ.get("HS", "http://synapse:8008")
USER = os.environ["USER_ID"]
STATE = os.environ.get("STATE", "/state/contacts.state")
ICLOUD_USER = os.environ.get("ICLOUD_USER", "")
ICLOUD_PASS = os.environ.get("ICLOUD_APP_PASSWORD", "").replace(" ", "")
CARDDAV_URL = os.environ.get("ICLOUD_CARDDAV_URL") or "https://contacts.icloud.com/"
BB_URL = (os.environ.get("BLUEBUBBLES_URL") or "").rstrip("/")
BB_PASSWORD = os.environ.get("BLUEBUBBLES_PASSWORD", "")
REFRESH_SECONDS = int(os.environ.get("REFRESH_SECONDS", "600"))

POINTER = "fit.simas.inbox.contacts"
REQUESTS = "fit.simas.inbox.contact_requests"
RESULTS = "fit.simas.inbox.contact_results"
AUTOREQ = "fit.simas.inbox.contact_requests_auto"  # from the people service (work, note, groups)


def as_token():
    if os.environ.get("AS_TOKEN"):
        return os.environ["AS_TOKEN"]
    text = open(os.environ.get("AS_TOKEN_FILE", "/app/doublepuppet.yaml")).read()
    return re.search(r'^as_token:\s*"?([^"\s]+)"?', text, re.M).group(1)


TOKEN = as_token()


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


# --- Matrix (acting as you through the double-puppet appservice) ------------

def matrix(method, path, body=None, raw=None, ctype="application/json"):
    sep = "&" if "?" in path else "?"
    url = f"{HS}{path}{sep}user_id={urllib.parse.quote(USER)}"
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(url, data=data, method=method, headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": ctype})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


def account_data(kind):
    try:
        return matrix("GET", f"/_matrix/client/v3/user/{urllib.parse.quote(USER)}/account_data/{kind}")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {}
        raise


def set_account_data(kind, content):
    matrix("PUT", f"/_matrix/client/v3/user/{urllib.parse.quote(USER)}/account_data/{kind}", content)


# --- CardDAV (iCloud) -------------------------------------------------------

NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:carddav"}


def dav(method, url, body=None, depth=None, headers=None, redirects=5):
    h = {"Authorization": "Basic " + base64.b64encode(f"{ICLOUD_USER}:{ICLOUD_PASS}".encode()).decode()}
    if body is not None:
        h["Content-Type"] = "application/xml; charset=utf-8" if body.lstrip().startswith(b"<") else "text/vcard; charset=utf-8"
    if depth is not None:
        h["Depth"] = str(depth)
    h.update(headers or {})
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 307, 308) and redirects and e.headers.get("Location"):
            return dav(method, urllib.parse.urljoin(url, e.headers["Location"]), body, depth, headers, redirects - 1)
        return e.code, dict(e.headers), e.read()


def propfind(url, props, depth=0):
    body = ('<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">'
            f"<d:prop>{props}</d:prop></d:propfind>").encode()
    status, _, data = dav("PROPFIND", url, body, depth)
    if status == 401:
        raise SystemExit("iCloud refused the login: check ICLOUD_USER and the app-specific password.")
    if status != 207:
        raise RuntimeError(f"PROPFIND {url}: HTTP {status}")
    return ET.fromstring(data)


def addressbooks():
    """Discover the address books: principal → address book home → books."""
    root = propfind(CARDDAV_URL, "<d:current-user-principal/>")
    principal = urllib.parse.urljoin(CARDDAV_URL, root.find(".//d:current-user-principal/d:href", NS).text.strip())
    root = propfind(principal, "<c:addressbook-home-set/>")
    home = urllib.parse.urljoin(principal, root.find(".//c:addressbook-home-set/d:href", NS).text.strip())
    root = propfind(home, "<d:resourcetype/><d:displayname/>", depth=1)
    books = []
    for resp in root.findall("d:response", NS):
        if resp.find(".//d:resourcetype/c:addressbook", NS) is not None:
            books.append(urllib.parse.urljoin(home, resp.find("d:href", NS).text.strip()))
    if not books:
        raise RuntimeError("no address book found in iCloud")
    return books


def unfold(text):
    return re.sub(r"\r?\n[ \t]", "", text).replace("\r\n", "\n").split("\n")


def unescape(v):
    return re.sub(r"\\([,;\\nN])", lambda m: "\n" if m.group(1) in "nN" else m.group(1), v)


LABELS = {"CELL": "mobile", "IPHONE": "iPhone", "HOME": "home", "WORK": "work", "MAIN": "main", "OTHER": "other",
          "PAGER": "pager", "FAX": "fax", "INTERNET": "", "VOICE": "", "PREF": "", "X-INTERNET": ""}


def apple_label(v):
    """'_$!<Mobile>!$_' → 'mobile'; custom labels stay as typed."""
    m = re.fullmatch(r"_\$!<(.+)>!\$_", v.strip())
    return (m.group(1).lower() if m else v.strip())


def entry_name(key):
    """('item1', 'TEL', ['type=CELL', ...]) from 'item1.TEL;type=CELL'."""
    head, *params = key.split(";")
    group, _, name = head.rpartition(".")
    return group, name.upper(), params


def type_label(params):
    types = []
    for p in params:
        k, _, v = p.partition("=")
        for t in (v if k.lower() == "type" else k).split(","):
            t = t.strip().upper()
            if t and LABELS.get(t, t.lower()):
                types.append(LABELS.get(t, t.lower()))
    for pref in ("iPhone", "mobile", "home", "work", "main"):
        if pref in types:
            return pref
    return types[0] if types else ""


def parse_vcard(text):
    """Name, phones and emails (for matching) plus the card's details (for the contact page).
    None for contact groups."""
    fields = {}
    phones, emails = [], []
    users = []  # X-INBOX-ID: the person's chat accounts in Inbox (Matrix user ids), written by Inbox
    labels = {}  # item group → X-ABLabel
    raw = []
    for line in unfold(text):
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        group, name, params = entry_name(key)
        if name == "X-ADDRESSBOOKSERVER-KIND" and value.strip().lower() == "group":
            return None
        if name == "X-ABLABEL" and group:
            labels[group] = apple_label(unescape(value))
        raw.append((group, name, params, value))
        if name == "TEL":
            phones.append(value.strip())
        elif name == "EMAIL":
            emails.append(value.strip().lower())
        elif name == "X-INBOX-ID" and value.strip().startswith("@"):
            users.append(value.strip())
        elif name in ("FN", "N", "ORG", "NICKNAME", "BDAY", "NOTE", "TITLE") and name not in fields:
            fields[name] = value.strip()
    # first name, then surname (from N), whatever order the card's FN was saved in
    n = " ".join(unescape(p).strip() for p in reversed((fields.get("N") or "").split(";")[:2]) if p.strip()) \
        or unescape(fields.get("FN", "")) or unescape(fields.get("ORG", "").split(";")[0]) or unescape(fields.get("NICKNAME", ""))
    nparts = (fields.get("N") or "").split(";") + ["", ""]
    d = {"first": unescape(nparts[1]), "last": unescape(nparts[0]),
         "org": unescape(fields.get("ORG", "").split(";")[0]), "title": unescape(fields.get("TITLE", "")),
         "bday": fields.get("BDAY", ""), "note": unescape(fields.get("NOTE", "")), "ph": [], "em": [], "adr": [], "url": []}
    for group, name, params, value in raw:
        label = labels.get(group) or type_label(params)
        if name == "TEL":
            d["ph"].append([label, value.strip()])
        elif name == "EMAIL":
            d["em"].append([label, value.strip()])
        elif name == "ADR":
            parts = [unescape(x).strip() for x in value.split(";")]
            d["adr"].append([label, ", ".join(x for x in parts[2:] if x)])
        elif name == "URL":
            d["url"].append([label, unescape(value).strip()])
    d = {k: v for k, v in d.items() if v}
    out = {"n": n.strip(), "p": phones, "e": emails, "d": d}
    if users:
        out["u"] = users
    keys = profile_keys([";".join([nm, *pr]) + ":" + v for _, nm, pr, v in raw if nm in ("X-SOCIALPROFILE", "URL")])
    if keys:
        out["k"] = sorted(keys)
    return out


def icloud_contacts(bare=False):
    """Cards with a phone, email or Inbox link (bare=True: also cards with only a name)."""
    out = []
    books = addressbooks()
    query = ('<?xml version="1.0" encoding="utf-8"?><c:addressbook-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">'
             "<d:prop><d:getetag/><c:address-data/></d:prop></c:addressbook-query>").encode()
    for book in books:
        status, _, data = dav("REPORT", book, query, depth=1)
        if status != 207:
            raise RuntimeError(f"REPORT {book}: HTTP {status}")
        for resp in ET.fromstring(data).findall("d:response", NS):
            card = resp.find(".//c:address-data", NS)
            if card is None or not card.text:
                continue
            c = parse_vcard(card.text)
            if c and c["n"] and (bare or c["p"] or c["e"] or c.get("u")):
                c["id"] = urllib.parse.urljoin(book, resp.find("d:href", NS).text.strip())
                out.append(c)
    return out, books[0]


def bluebubbles_contacts():
    url = f"{BB_URL}/api/v1/contact?{urllib.parse.urlencode({'password': BB_PASSWORD})}"
    with urllib.request.urlopen(urllib.request.Request(url), timeout=120) as r:
        data = json.loads(r.read()).get("data") or []
    out = []
    for c in data:
        name = (c.get("displayName") or " ".join(x for x in [c.get("firstName"), c.get("lastName")] if x) or c.get("nickname") or "").strip()
        phones = [p["address"] for p in c.get("phoneNumbers") or [] if p.get("address")]
        emails = [e["address"].lower() for e in c.get("emails") or [] if e.get("address")]
        if name and (phones or emails):
            out.append({"id": c.get("id"), "n": name, "p": phones, "e": emails})
    return out


# --- refresh: contacts → app -----------------------------------------------

BOOK = None  # where new contacts go (iCloud)


def refresh(force=False):
    global BOOK
    if ICLOUD_USER and ICLOUD_PASS:
        contacts, BOOK = icloud_contacts(bare=True)
        if heal(contacts):  # an edit on the iPhone dropped links: put them back, then read again
            contacts, BOOK = icloud_contacts(bare=True)
        contacts = [c for c in contacts if c["p"] or c["e"] or c.get("u")]
        source = "icloud"
    elif BB_URL and BB_PASSWORD:
        contacts, source = bluebubbles_contacts(), "bluebubbles"
    else:
        log("no contacts source configured (ICLOUD_USER/ICLOUD_APP_PASSWORD or BLUEBUBBLES_*)")
        return
    if not contacts:
        log(f"{source} returned no contacts; leaving the app's copy as it is")
        return
    contacts = [{k: v for k, v in c.items() if k != "k"} for c in contacts]  # profile keys are for the link pass only
    contacts.sort(key=lambda c: (c["n"], c.get("id") or ""))
    payload = json.dumps({"v": 1, "source": source, "contacts": contacts}, ensure_ascii=False, separators=(",", ":")).encode()
    digest = hashlib.sha256(payload).hexdigest()
    try:
        if not force and open(STATE).read().strip() == digest:
            return
    except FileNotFoundError:
        pass
    mxc = matrix("POST", "/_matrix/media/v3/upload?filename=contacts.json", raw=payload)["content_uri"]
    set_account_data(POINTER, {"url": mxc, "count": len(contacts), "sha256": digest, "source": source, "writable": source == "icloud"})
    os.makedirs(os.path.dirname(STATE) or ".", exist_ok=True)
    with open(STATE, "w") as f:
        f.write(digest)
    log(f"contacts updated: {len(contacts)} from {source}")


# --- requests: confirmed changes → iCloud ----------------------------------

def normalize_phone(raw):
    """Digits in international form, like the app: old Lithuanian '8 6…' and '6…' numbers become 370…."""
    d = re.sub(r"[^\d+]", "", raw or "")
    if d.startswith("+"):
        return d[1:]
    if d.startswith("00"):
        return d[2:]
    if re.fullmatch(r"8[3-9]\d{7}", d):
        return "370" + d[1:]
    if re.fullmatch(r"6\d{7}", d):
        return "370" + d
    return d


def vcard_lines(phones, emails, users=()):
    return [f"TEL;type=CELL;type=VOICE:+{p}" for p in phones] + [f"EMAIL;type=INTERNET:{e}" for e in emails] + inbox_id_lines(users)


GHOST = re.compile(r"^@[a-z0-9]+_[^:\s]+:[a-z0-9.-]+$")


def fb_profile(fbid):
    # like Apple's own: Contacts shows a social profile by its x-user
    return f"X-SOCIALPROFILE;type=facebook;x-user={fbid};x-userid={fbid}:https://www.facebook.com/profile.php?id={fbid}"


def inbox_id_lines(users):
    """Link the card to the person's chats in Inbox: one X-INBOX-ID per chat account (invisible in
    Contacts, kept by iCloud). The visible profiles are added by enrich_card."""
    return [f"X-INBOX-ID:{u}" for u in users if GHOST.match(u) and not u.startswith("@fbh_")]


# --- visible profiles: Messenger, Instagram, WhatsApp, Telegram, openable from Contacts ----------

PROFILES_FILE = os.path.join(os.path.dirname(STATE) or ".", "profiles.json")  # optional fallback when the databases are unreachable


def load_profiles():
    """Instagram usernames and the numbers behind WhatsApp's hidden IDs, read from the bridges'
    databases (read-only user). Falls back to profiles.json if the databases can't be reached."""
    if os.environ.get("PG_PASSWORD"):
        try:
            import psycopg
            kw = dict(host=os.environ.get("PG_HOST", "postgres"), user=os.environ.get("PG_USER", "inbox_reader"),
                      password=os.environ["PG_PASSWORD"], connect_timeout=10)
            out = {}
            with psycopg.connect(dbname="instagram", **kw) as c:
                out["ig"] = dict(c.execute("select id, metadata->>'username' from ghost where coalesce(metadata->>'username', '') <> ''").fetchall())
            with psycopg.connect(dbname="whatsapp", **kw) as c:
                out["lid"] = {l.split("@")[0]: p.split("@")[0] for l, p in c.execute("select lid, pn from whatsmeow_lid_map where pn <> ''").fetchall()}
            return out
        except Exception as e:  # noqa: BLE001
            log("profiles from the bridges' databases:", e)
    try:
        return json.load(open(PROFILES_FILE))
    except (FileNotFoundError, ValueError):
        return {}


def ghost_parts(u):
    local = re.sub(r"=([0-9a-f]{2})", lambda m: chr(int(m.group(1), 16)), u[1:].split(":")[0])
    net, _, rest = local.partition("_")
    return net, rest


def profile_for(u, prof):
    """(key, line) for the profile that opens this chat account's app, or None. Lines as Apple and
    the apps write them; "ITEM." becomes a free itemN. group (for a labelled link)."""
    net, rest = ghost_parts(u)
    if net == "facebook" and rest.isdigit():
        return "fb:" + rest, fb_profile(rest)
    if net == "instagram":
        un = (prof.get("ig") or {}).get(rest)
        if un:
            return "ig:" + un.lower(), f"X-SOCIALPROFILE;type=instagram;x-user={un}:https://www.instagram.com/{un}"
    if net == "whatsapp":
        num = rest if rest.isdigit() else (prof.get("lid") or {}).get(rest[4:]) if rest.startswith("lid-") else None
        if num and len(num) >= 8:
            return "wa:" + num[-9:], (f"X-SOCIALPROFILE;type=WhatsApp;x-user=+{num};x-userid={num}@s.whatsapp.net;"
                                      f"x-teamidentifier=57T9237FN3;x-bundleidentifiers=net.whatsapp.WhatsApp:x-apple:+{num}")
    if net == "telegram" and rest.isdigit():
        return "tg:" + rest, [f"ITEM.URL:tg://user?id={rest}", "ITEM.X-ABLabel:Telegram"]
    return None


def profile_keys(lines):
    """Which profiles a card already has (also ones the apps or he added himself)."""
    keys = set()
    for l in lines:
        low = l.lower()
        if "socialprofile" in low or l.split(":", 1)[0].upper().endswith("URL"):
            for m in re.finditer(r"(?:x-userid=|profile\.php\?id=)(\d+)", l):
                if "facebook" in low:
                    keys.add("fb:" + m.group(1))
            m = re.search(r"instagram\.com/([A-Za-z0-9._]+)", l) or (re.search(r"x-user=([A-Za-z0-9._]+)", l) if "instagram" in low else None)
            if m:
                keys.add("ig:" + m.group(1).lower())
            if "whatsapp" in low:
                for m in re.finditer(r"\+?[\d ()-]{8,}", l):
                    d = re.sub(r"\D", "", m.group())
                    if len(d) >= 8:
                        keys.add("wa:" + d[-9:])
            m = re.search(r"tg://user\?id=(\d+)", l)
            if m:
                keys.add("tg:" + m.group(1))
    return keys


def enrich_card(href, users, prof=None):
    """Add the missing X-INBOX-ID lines and openable profiles for these chat accounts. Returns what was added."""
    prof = load_profiles() if prof is None else prof
    for _ in range(2):
        status, headers, data = dav("GET", href)
        if status != 200:
            raise RuntimeError(f"couldn't read the contact (HTTP {status})")
        etag = headers.get("ETag") or headers.get("Etag") or headers.get("etag")
        text = data.decode()
        nl = "\r\n" if "\r\n" in text else "\n"
        lines = list(unfold(text))
        have_ids = {l.split(":", 1)[1].strip() for l in lines if l.upper().startswith("X-INBOX-ID:")}
        have = profile_keys(lines)
        item = max([int(m.group(1)) for l in lines for m in [re.match(r"^item(\d+)\.", l, re.I)] if m] + [0])
        add, what = [], []
        for u in dict.fromkeys(users):
            if not GHOST.match(u) or u.startswith("@fbh_"):
                continue
            if u not in have_ids:
                add.append(f"X-INBOX-ID:{u}")
                have_ids.add(u)
            pf = profile_for(u, prof)
            if pf and pf[0] not in have:
                key, line = pf
                for l in ([line] if isinstance(line, str) else line):
                    if l.startswith("ITEM."):
                        l = f"item{item + 1}." + l[5:]
                    add.append(l)
                if not isinstance(line, str):
                    item += 1
                have.add(key)
                what.append(key.split(":")[0])
        if not add:
            return []
        idx = text.rstrip().rfind("END:VCARD")
        new = text[:idx] + nl.join(add) + nl + "END:VCARD" + nl
        status, _, _ = dav("PUT", href, new.encode(), headers={"If-Match": etag} if etag else {})
        if status in (200, 201, 204):
            return what or ["link"]
        if status != 412:
            raise RuntimeError(f"iCloud refused the change (HTTP {status})")
    raise RuntimeError("the contact kept changing; try again")


def esc(v):
    return re.sub(r"([,;\\])", r"\\\1", v)


def update_card(href, phones, emails, users=()):
    for _ in range(2):
        status, headers, data = dav("GET", href)
        if status != 200:
            raise RuntimeError(f"couldn't read the contact (HTTP {status})")
        etag = headers.get("ETag") or headers.get("Etag") or headers.get("etag")
        text = data.decode()
        nl = "\r\n" if "\r\n" in text else "\n"
        existing = parse_vcard(text) or {"p": [], "e": []}
        have = {normalize_phone(p)[-9:] for p in existing["p"]}
        add = vcard_lines([p for p in phones if normalize_phone(p)[-9:] not in have], [e for e in emails if e.lower() not in existing["e"]],
                          [u for u in users if u not in existing.get("u", [])])
        if not add:
            return "already on the card"
        idx = text.rstrip().rfind("END:VCARD")
        new = text[:idx] + nl.join(add) + nl + "END:VCARD" + nl
        status, _, _ = dav("PUT", href, new.encode(), headers={"If-Match": etag} if etag else {})
        if status in (200, 201, 204):
            return "updated"
        if status != 412:  # 412: changed meanwhile → read again and retry once
            raise RuntimeError(f"iCloud refused the change (HTTP {status})")
    raise RuntimeError("the contact kept changing; try again")


# What a label becomes on the card: Apple's own TYPEs, or a custom X-ABLabel.
TEL_TYPES = {"mobile": "type=CELL;type=VOICE", "iphone": "type=IPHONE;type=CELL;type=VOICE", "home": "type=HOME;type=VOICE",
             "work": "type=WORK;type=VOICE", "main": "type=MAIN", "other": "type=OTHER;type=VOICE", "": "type=VOICE"}
EMAIL_TYPES = {"home": "type=HOME", "work": "type=WORK", "other": "type=OTHER", "": ""}


def card_entries(text):
    """The card as a list of logical lines, each kept exactly as written (folding included)."""
    entries = []
    for physical in re.split(r"\r?\n", text):
        if physical[:1] in (" ", "\t") and entries:
            entries[-1] += "\r\n" + physical
        elif physical:
            entries.append(physical)
    return entries


def bday_value(v):
    v = (v or "").strip()
    if not v:
        return ""
    if not re.fullmatch(r"(\d{4}|--)-?\d{2}-?\d{2}", v):
        raise RuntimeError(f"birthday should look like 1990-05-31, not {v!r}")
    return v


def edit_card(href, ch):
    """Change only the fields in `ch` (first/last, org, title, bday, note, ph, em); the rest
    of the card (photo, addresses, anything Inbox doesn't show) stays exactly as it was."""
    for _ in range(2):
        status, headers, data = dav("GET", href)
        if status != 200:
            raise RuntimeError(f"couldn't read the contact (HTTP {status})")
        etag = headers.get("ETag") or headers.get("Etag") or headers.get("etag")
        entries = card_entries(data.decode())
        parsed = [(e, *entry_name(re.sub(r"\r\n[ \t]", "", e).split(":", 1)[0])) for e in entries]
        drop = set()
        if "ph" in ch:
            drop |= {"TEL"}
        if "em" in ch:
            drop |= {"EMAIL"}
        dropped_groups = {g for _, g, n, _ in parsed if n in drop and g}
        kept, used = [], set()
        for e, g, n, _ in parsed:
            if n in drop or (n == "X-ABLABEL" and g in dropped_groups):
                continue
            if ("first" in ch or "last" in ch) and n in ("N", "FN"):
                continue
            if ("org" in ch and n == "ORG") or ("title" in ch and n == "TITLE") or ("bday" in ch and n == "BDAY") or ("note" in ch and n == "NOTE"):
                continue
            if g:
                used.add(g)
            kept.append(e)
        old = parse_vcard(data.decode()) or {"d": {}}
        od = old.get("d", {})
        add = []
        if "first" in ch or "last" in ch:
            first = ch.get("first", od.get("first", "")).strip()
            last = ch.get("last", od.get("last", "")).strip()
            if not (first or last):
                raise RuntimeError("the contact needs a name")
            fn = " ".join(x for x in (first, last) if x)  # first name, then surname
            add += [f"N:{esc(last)};{esc(first)};;;", f"FN:{esc(fn)}"]
        if ch.get("org", "").strip():
            add.append(f"ORG:{esc(ch['org'].strip())};")
        if ch.get("title", "").strip():
            add.append(f"TITLE:{esc(ch['title'].strip())}")
        if bday_value(ch.get("bday")):
            add.append(f"BDAY;value=date:{bday_value(ch['bday'])}")
        if ch.get("note", "").strip():
            add.append("NOTE:" + esc(ch["note"].strip()).replace("\n", "\\n"))
        n = 0

        def group():
            nonlocal n
            while True:
                n += 1
                if f"item{n}" not in used:
                    used.add(f"item{n}")
                    return f"item{n}"
        for i, (label, value) in enumerate(ch.get("ph", [])):
            digits = normalize_phone(value)
            if not digits:
                continue
            types = TEL_TYPES.get(label.lower())
            pref = ";type=pref" if i == 0 else ""
            if types is not None:
                add.append(f"TEL;{types}{pref}:+{digits}")
            else:
                g = group()
                add += [f"{g}.TEL;type=VOICE{pref}:+{digits}", f"{g}.X-ABLabel:{esc(label)}"]
        for i, (label, value) in enumerate(ch.get("em", [])):
            value = value.strip()
            if "@" not in value:
                continue
            types = EMAIL_TYPES.get(label.lower())
            pref = ";type=pref" if i == 0 else ""
            if types is not None:
                add.append(f"EMAIL;type=INTERNET{';' + types if types else ''}{pref}:{value}")
            else:
                g = group()
                add += [f"{g}.EMAIL;type=INTERNET{pref}:{value}", f"{g}.X-ABLabel:{esc(label)}"]
        end = max(i for i, e in enumerate(kept) if e.upper().startswith("END:VCARD"))
        new = "\r\n".join(kept[:end] + add + kept[end:]) + "\r\n"
        status, _, _ = dav("PUT", href, new.encode(), headers={"If-Match": etag} if etag else {})
        if status in (200, 201, 204):
            return "saved"
        if status != 412:  # 412: changed meanwhile → read again and retry once
            raise RuntimeError(f"iCloud refused the change (HTTP {status})")
    raise RuntimeError("the contact kept changing; try again")


def create_card(name, phones, emails, users=()):
    if not BOOK:
        raise RuntimeError("no iCloud address book")
    parts = name.split()
    last = parts.pop() if len(parts) > 1 else ""
    uid = str(uuid.uuid4()).upper()
    card = "\r\n".join(["BEGIN:VCARD", "VERSION:3.0", f"UID:{uid}", f"FN:{esc(name)}", f"N:{esc(last)};{esc(' '.join(parts))};;;",
                        *vcard_lines(phones, emails, users), "END:VCARD"]) + "\r\n"
    href = BOOK.rstrip("/") + f"/{uid}.vcf"
    status, _, _ = dav("PUT", href, card.encode(), headers={"If-None-Match": "*"})
    if status not in (200, 201, 204):
        raise RuntimeError(f"iCloud refused the new contact (HTTP {status})")
    if users:
        try:
            enrich_card(href, users)
        except Exception as e:  # the card is there; profiles come with the next link pass
            log(f"profiles for the new contact: {e}")
    return "created"


# --- iCloud groups (circles and tags from the people service) ---------------

def card_uid(href):
    status, _, data = dav("GET", href)
    if status != 200:
        raise RuntimeError(f"couldn't read the contact (HTTP {status})")
    m = re.search(r"^UID:(.+)$", data.decode(), re.M | re.I)
    if not m:
        raise RuntimeError("the contact has no UID")
    return m.group(1).strip()


def group_cards():
    """{name: (href, etag, text)} for the contact groups in the address book."""
    query = ('<?xml version="1.0" encoding="utf-8"?><c:addressbook-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav">'
             "<d:prop><d:getetag/><c:address-data/></d:prop></c:addressbook-query>").encode()
    status, _, data = dav("REPORT", BOOK, query, depth=1)
    if status != 207:
        raise RuntimeError(f"REPORT groups: HTTP {status}")
    out = {}
    for resp in ET.fromstring(data).findall("d:response", NS):
        card = resp.find(".//c:address-data", NS)
        if card is None or not card.text or "X-ADDRESSBOOKSERVER-KIND:group" not in card.text.replace("\r", ""):
            continue
        fn = re.search(r"^FN:(.*)$", card.text, re.M)
        etag = resp.find(".//d:getetag", NS)
        if fn:
            out[unescape(fn.group(1).strip())] = (urllib.parse.urljoin(BOOK, resp.find("d:href", NS).text.strip()),
                                                  etag.text if etag is not None else None, card.text)
    return out


_groups = {}  # group cards, read once per batch of requests


def set_groups(href, groups, managed):
    """Put the contact in exactly `groups` among the `managed` group names (other groups untouched)."""
    uid = card_uid(href)
    member = f"X-ADDRESSBOOKSERVER-MEMBER:urn:uuid:{uid}"
    if not _groups:
        _groups.update(group_cards())
    existing = _groups
    changed = 0
    for name in sorted(set(managed) | set(groups)):
        want = name in groups
        if name not in existing:
            if not want:
                continue
            gid = str(uuid.uuid4()).upper()
            text = "\r\n".join(["BEGIN:VCARD", "VERSION:3.0", f"UID:{gid}", f"N:{esc(name)};;;;", f"FN:{esc(name)}",
                                 "X-ADDRESSBOOKSERVER-KIND:group", member, "END:VCARD"]) + "\r\n"
            ghref = BOOK.rstrip("/") + f"/{gid}.vcf"
            status, h, _ = dav("PUT", ghref, text.encode(), headers={"If-None-Match": "*"})
            if status not in (200, 201, 204):
                raise RuntimeError(f"iCloud refused the group {name} (HTTP {status})")
            existing[name] = (ghref, h.get("ETag") or h.get("etag"), text)
            changed += 1
            continue
        ghref, etag, text = existing[name]
        entries = card_entries(text)
        has = any(re.sub(r"\r\n[ \t]", "", e).strip().lower() == member.lower() for e in entries)
        if want == has:
            continue
        if want:
            end = max(i for i, e in enumerate(entries) if e.upper().startswith("END:VCARD"))
            entries = entries[:end] + [member] + entries[end:]
        else:
            entries = [e for e in entries if re.sub(r"\r\n[ \t]", "", e).strip().lower() != member.lower()]
        text = "\r\n".join(entries) + "\r\n"
        status, h, _ = dav("PUT", ghref, text.encode(), headers={"If-Match": etag} if etag else {})
        if status == 412:  # changed elsewhere meanwhile: read the groups again next time
            _groups.clear()
        if status not in (200, 201, 204):
            raise RuntimeError(f"iCloud refused the change to {name} (HTTP {status})")
        existing[name] = (ghref, h.get("ETag") or h.get("etag"), text)
        changed += 1
    return f"groups: {', '.join(groups) or 'none'}" + ("" if changed else " (no change)")


def process_requests():
    if not (ICLOUD_USER and ICLOUD_PASS):
        return False
    requests = (account_data(REQUESTS).get("requests") or []) + (account_data(AUTOREQ).get("requests") or [])
    results = account_data(RESULTS).get("results") or {}
    todo = [r for r in requests if r.get("rid") and r["rid"] not in results]
    if not todo:
        return False
    if BOOK is None:
        refresh()
    _groups.clear()
    for r in todo:
        phones = [re.sub(r"\D", "", p) for p in r.get("phones") or [] if re.sub(r"\D", "", p)]
        emails = [e for e in r.get("emails") or [] if "@" in e]
        users = [u for u in r.get("users") or [] if isinstance(u, str)]
        try:
            if r.get("kind") == "groups" and r.get("href") and isinstance(r.get("groups"), list):
                msg = set_groups(r["href"], [str(g) for g in r["groups"]], [str(g) for g in r.get("managed") or []])
            elif r.get("kind") == "edit" and r.get("href") and isinstance(r.get("changes"), dict):
                msg = edit_card(r["href"], r["changes"])
            elif r.get("kind") == "update" and r.get("href"):
                msg = update_card(r["href"], phones, emails, users)
                if users and enrich_card(r["href"], users) and msg == "already on the card":
                    msg = "updated"
            elif r.get("kind") == "create" and r.get("name"):
                msg = create_card(r["name"].strip(), phones, emails, users)
            else:
                raise RuntimeError("incomplete request")
            results[r["rid"]] = {"ok": True, "message": msg, "at": int(time.time() * 1000)}
            log(f"contact {r.get('kind')}: {msg}")
        except Exception as e:  # report back to the app instead of failing the service
            results[r["rid"]] = {"ok": False, "message": str(e), "at": int(time.time() * 1000)}
            log(f"contact {r.get('kind')} failed: {e}")
    # the people service's requests are done: take them off its queue (so they never run twice)
    done = {r["rid"] for r in todo}
    auto = account_data(AUTOREQ).get("requests") or []
    if any(r.get("rid") in done for r in auto):
        set_account_data(AUTOREQ, {"requests": [r for r in auto if r.get("rid") not in done]})
    # keep the newest 100 outcomes
    results = dict(sorted(results.items(), key=lambda kv: kv[1].get("at", 0))[-100:])
    set_account_data(RESULTS, {"results": results})
    return True



# --- links: write each person's chat accounts onto their card (X-INBOX-ID) ------
# So the app can tie a chat to its card even where the chat has no number or email
# (Messenger, Instagram, Telegram, WhatsApp hidden numbers), and the link survives.

PEOPLE = "fit.simas.inbox.people"
# sky's own memory of the links (card UID -> chat accounts): editing a card on the iPhone can drop the
# X-INBOX-ID lines, and a card with no number or email has nothing else to find it by again
LINKS_FILE = os.path.join(os.path.dirname(STATE) or ".", "contact-links.json")
LINK_SECONDS = int(os.environ.get("LINK_SECONDS", "86400"))  # full pass: a daily safety net (new chats are linked as they appear)


def unhex(local):
    return re.sub(r"=([0-9a-f]{2})", lambda m: chr(int(m.group(1), 16)), local)


def ghost_phone(uid):
    local = unhex(uid[1:].split(":")[0])
    if "@" in local or re.match(r"^[a-z]+_lid[-_=]", local, re.I):
        return None
    if not re.match(r"^(whatsapp|imessage2?|signal)_", local):
        return None
    d = re.sub(r"\D", "", re.sub(r"^(tel|sms)[_=:]", "", local.split("_", 1)[1]))
    return d if len(d) >= 8 else None


def ghost_email(uid):
    local = unhex(uid[1:].split(":")[0])
    rest = re.sub(r"^mailto[_:]", "", local.split("_", 1)[-1])
    return rest.lower() if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", rest, re.I) else None


def name_key(s):
    import unicodedata
    s = "".join(ch for ch in unicodedata.normalize("NFD", s or "") if unicodedata.category(ch) != "Mn")
    return " ".join(sorted(re.findall(r"[^\W_]+", s.lower())))


def room_dm(rid):
    """(ghost, display name) if this is a one-to-one chat with someone on another app, else None."""
    try:
        members = matrix("GET", f"/_matrix/client/v3/rooms/{urllib.parse.quote(rid)}/joined_members").get("joined", {})
    except urllib.error.HTTPError:
        return None
    ghosts = [u for u in members if u != USER and GHOST.match(u) and not u.startswith("@fbh_")]
    if len(ghosts) == 1 and len(members) <= 3:
        return ghosts[0], (members[ghosts[0]] or {}).get("display_name") or ""
    return None


def uid_of(href):
    return href.rstrip("/").rsplit("/", 1)[-1].removesuffix(".vcf")


def load_links():
    try:
        return json.load(open(LINKS_FILE))
    except (FileNotFoundError, ValueError):
        return {}


def save_links(remembered, contacts):
    live = {uid_of(c["id"]) for c in contacts}
    with open(LINKS_FILE, "w") as f:
        json.dump({k: v for k, v in remembered.items() if k in live and v}, f)


def link_pass(dry=False, rooms=None):
    """Tie chats to cards and write the chat accounts (X-INBOX-ID) and openable profiles onto them.
    Each saved person (all their chats together) and each other one-to-one chat is tied to a card when
    exactly one card fits: by a link already on it (or remembered), phone number or email, or else, for
    apps without numbers, by a full name only one card has. rooms: only the people/chats with these rooms
    (a new chat, a changed person); None: everything. Returns how many cards changed."""
    if not (ICLOUD_USER and ICLOUD_PASS):
        return 0
    contacts, _ = icloud_contacts(bare=True)
    by_tail, by_email, by_user, by_name = {}, {}, {}, {}
    for c in contacts:
        for p in c["p"]:
            n = normalize_phone(p)
            if len(n) >= 8:
                by_tail.setdefault(n[-9:], set()).add(c["id"])
        for e in c["e"]:
            by_email.setdefault(e, set()).add(c["id"])
        for u in c.get("u", []):
            by_user.setdefault(u, set()).add(c["id"])
        by_name.setdefault(name_key(c["n"]), set()).add(c["id"])
    cards = {c["id"]: c for c in contacts}
    remembered = load_links()
    for c in contacts:  # remember what's on the cards now, and find cards by what was on them before
        key = uid_of(c["id"])
        remembered[key] = list(dict.fromkeys(remembered.get(key, []) + c.get("u", [])))
        for u in remembered[key]:
            by_user.setdefault(u, set()).add(c["id"])

    people = (account_data(PEOPLE).get("people") or {})
    if rooms is None:
        dms = {r: d for r in matrix("GET", "/_matrix/client/v3/joined_rooms").get("joined_rooms", []) for d in [room_dm(r)] if d}
        wanted = None
    else:
        wanted = set(rooms)
        for p in people.values():  # a chat in a person brings the person's other chats along
            if wanted & set(p.get("rooms") or []):
                wanted |= set(p.get("rooms") or [])
        dms = {r: d for r in wanted for d in [room_dm(r)] if d}
    units, taken = [], set()
    for p in people.values():  # a saved person: all their chats together
        taken.update(p.get("rooms") or [])
        prs = [r for r in p.get("rooms") or [] if r in dms]
        if prs:
            names = [dms[r][1] for r in prs] + ([p.get("name")] if p.get("nameSource") == "user" else [])
            units.append(([dms[r][0] for r in prs], names))
    for rid, (g, dn) in dms.items():  # chats not combined into a person
        if rid not in taken:
            units.append(([g], [dn]))

    prof = load_profiles()
    changed = 0
    for ghosts, names in units:
        found = set()
        for u in ghosts:
            found |= by_user.get(u, set())
            ph = ghost_phone(u)
            if ph:
                found |= by_tail.get(ph[-9:], set())
            em = ghost_email(u)
            if em:
                found |= by_email.get(em, set())
        how = "number/email/link"
        if not found:
            # no number or email in common: a full name (2+ words) that exactly one card has
            fits = set()
            for n in names:
                k = name_key(re.sub(r"[^\w\s'-]", " ", n or ""))
                if len(k.split()) >= 2 and len(by_name.get(k, ())) == 1:
                    fits |= by_name[k]
            found, how = fits, "name"
        if len(found) != 1:
            continue  # no card, or several (ambiguous): leave it
        card = cards[next(iter(found))]
        ghosts = list(dict.fromkeys(ghosts))
        new_ids = [u for u in ghosts if u not in card.get("u", [])]
        want = {pf[0] for u in ghosts for pf in [profile_for(u, prof)] if pf}
        if not new_ids and want <= set(card.get("k", [])):
            continue
        if dry:
            log(f"link {card['n']} ({how}): +{len(new_ids)} account(s), profiles {sorted(k.split(':')[0] for k in want - set(card.get('k', [])))} (dry run)")
            continue
        try:
            what = enrich_card(card["id"], ghosts, prof)
            if what:
                changed += 1
                log(f"link {card['n']} ({how}): {', '.join(what)}")
            key = uid_of(card["id"])
            remembered[key] = list(dict.fromkeys(remembered.get(key, []) + ghosts))
            card.setdefault("u", []).extend(new_ids)
            card["k"] = list(set(card.get("k", [])) | want)
        except Exception as e:
            log(f"link {card['n']} failed: {e}")
    if not dry:
        save_links(remembered, contacts)
    return changed


def heal(contacts):
    """Put back links and profiles that an edit on the iPhone dropped (from sky's memory of them).
    Runs in every refresh, so an edited card is repaired within minutes. Returns how many cards changed."""
    remembered = load_links()
    prof = None
    changed = 0
    for c in contacts:
        mem = remembered.get(uid_of(c["id"]), [])
        if not mem:
            continue
        lost = [u for u in mem if u not in c.get("u", [])]
        if not lost:
            prof = load_profiles() if prof is None else prof
            if {pf[0] for u in mem for pf in [profile_for(u, prof)] if pf} <= set(c.get("k", [])):
                continue
        try:
            what = enrich_card(c["id"], mem, prof)
            if what:
                changed += 1
                log(f"repaired {c['n']}: {', '.join(what)}")
        except Exception as e:
            log(f"repair {c['n']} failed: {e}")
    return changed


def main():
    if "--link" in sys.argv:  # one link pass now (add --dry-run to only list)
        n = link_pass(dry="--dry-run" in sys.argv)
        log(f"links: {n} card(s) updated")
        if n:
            refresh()
        return
    if "--once" in sys.argv:
        refresh()
        if process_requests():
            refresh()
        return
    listen()


# --- events: Matrix /sync instead of polling ----------------------------------
# Wakes up when a chat appears or someone joins one (link that chat's card now), when the app
# asks for a contact change (do it now), or when people are combined in the app (link them).
# iCloud has no push, so cards are still read every REFRESH_SECONDS (edits repaired then), and a
# full link pass runs once a day as a safety net.

SYNC_FILE = os.path.join(os.path.dirname(STATE) or ".", "sync.json")
SYNC_FILTER = json.dumps({
    "presence": {"types": []},
    "account_data": {"types": [PEOPLE, REQUESTS, AUTOREQ]},
    "room": {"timeline": {"limit": 5, "types": ["m.room.member"]}, "state": {"types": ["m.room.member"], "lazy_load_members": True},
             "ephemeral": {"types": []}, "account_data": {"types": []}},
}, separators=(",", ":"))
START_FILTER = json.dumps({"presence": {"types": []}, "account_data": {"types": []}, "room": {"rooms": []}}, separators=(",", ":"))


def sync(since, filt, timeout_ms):
    q = f"/_matrix/client/v3/sync?timeout={timeout_ms}&filter={urllib.parse.quote(filt)}" + (f"&since={urllib.parse.quote(since)}" if since else "")
    url = f"{HS}{q}&user_id={urllib.parse.quote(USER)}"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(req, timeout=timeout_ms / 1000 + 60) as r:
        return json.loads(r.read())


def joined_chats(resp):
    """Rooms where you or someone from another app just joined (a new chat, or its contact arriving)."""
    out = set()
    for rid, room in (resp.get("rooms", {}).get("join") or {}).items():
        for ev in (room.get("state", {}).get("events") or []) + (room.get("timeline", {}).get("events") or []):
            sk = ev.get("state_key") or ""
            if ev.get("type") == "m.room.member" and (ev.get("content") or {}).get("membership") == "join" \
                    and (sk == USER or (GHOST.match(sk) and not sk.startswith("@fbh_"))):
                out.add(rid)
                break
    return out


def people_rooms():
    return {pid: tuple(sorted(p.get("rooms") or [])) for pid, p in (account_data(PEOPLE).get("people") or {}).items()}


def listen():
    try:
        since = json.load(open(SYNC_FILE)).get("since")
    except (FileNotFoundError, ValueError):
        since = None
    if not since:  # start from now (a full first sync of thousands of rooms is far too heavy)
        since = sync(None, START_FILTER, 0)["next_batch"]
    refresh()
    process_requests() and refresh()
    last, last_link = time.time(), 0
    known = people_rooms()
    log("listening for new chats and requests")
    while True:
        try:
            resp = sync(since, SYNC_FILTER, 30000)
            since = resp["next_batch"]
            with open(SYNC_FILE, "w") as f:
                json.dump({"since": since}, f)
            types = {e.get("type") for e in (resp.get("account_data") or {}).get("events") or []}
            if types & {REQUESTS, AUTOREQ} and process_requests():
                refresh()
                last = time.time()
            rooms = joined_chats(resp)
            if PEOPLE in types:  # people combined or split in the app: link the ones that changed
                now = people_rooms()
                for pid, rs in now.items():
                    if known.get(pid) != rs:
                        rooms |= set(rs)
                known = now
            if rooms:
                if link_pass(rooms=rooms):
                    refresh()
                    last = time.time()
            if time.time() - last_link > LINK_SECONDS:  # the daily safety net
                last_link = time.time()
                if link_pass():
                    refresh()
                    last = time.time()
            if time.time() - last > REFRESH_SECONDS:
                refresh()
                last = time.time()
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")[:200]
            log("sync error:", e.code, body)
            if e.code == 400 or "M_UNKNOWN_POS" in body:  # the position is no longer valid: start from now
                since = sync(None, START_FILTER, 0)["next_batch"]
            time.sleep(5)
        except SystemExit as e:
            log(e)
            time.sleep(600)
        except Exception as e:  # noqa: BLE001
            log("error:", e)
            time.sleep(10)

if __name__ == "__main__":
    main()
