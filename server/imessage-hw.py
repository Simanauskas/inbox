#!/usr/bin/env python3
"""Turn a Mac's hardware details into the hardware key the iMessage bridge (`imessage2`) logs in with.

The same values the bridge's own extract-key tool reads, but collected with commands every Mac
already has (no Go or Xcode needed — the 2013 MacBook Air on Big Sur works). On the Mac:

  { ioreg -a -r -d 1 -c IOPlatformExpertDevice; echo @@; ioreg -a -r -d 1 -p IODeviceTree -n options; echo @@;
    nvram 4D1EDE05-38C7-4A6A-9CC6-4BCCA8B38C14:ROM; echo @@; nvram 4D1EDE05-38C7-4A6A-9CC6-4BCCA8B38C14:MLB; echo @@;
    diskutil info -plist /; echo @@; ifconfig en0 | awk '/ether/{print $2}'; echo @@;
    sw_vers -productVersion; sysctl -n kern.osversion; uname -r; sysctl -n hw.model; } 2>&1 | ssh root@SKY 'umask 077; cat > /root/projects/inbox/server/imessage-hw.txt'

Then on sky:  python3 imessage-hw.py imessage-hw.txt > data/imessage2/hardware-key.txt
The key identifies that Mac to Apple: keep it private (never in chat, git or the app).
"""
import base64, json, plistlib, re, sys

GUID = "4D1EDE05-38C7-4A6A-9CC6-4BCCA8B38C14"


def plist(part):
    part = part.strip()
    i = part.find("<?xml")
    if i < 0:
        return None
    try:
        return plistlib.loads(part[i:].encode())
    except Exception:
        return None


def first_dict(p):
    if isinstance(p, list):
        p = p[0] if p else {}
    return p if isinstance(p, dict) else {}


def as_str(v):
    if isinstance(v, bytes):
        return v.rstrip(b"\0").decode(errors="replace")
    return v if isinstance(v, str) else ""


def as_bytes(v):
    if isinstance(v, bytes):
        return v
    if isinstance(v, str):
        return v.encode()
    return b""


def nvram_value(line):
    """`nvram` prints NAME<tab>VALUE with binary bytes as %xx."""
    if "\t" not in line:
        return b""
    v = line.split("\t", 1)[1].rstrip("\n")
    out = bytearray()
    i = 0
    while i < len(v):
        if v[i] == "%" and re.fullmatch(r"[0-9a-fA-F]{2}", v[i + 1:i + 3] or ""):
            out.append(int(v[i + 1:i + 3], 16))
            i += 3
        else:
            out += v[i].encode("latin-1", errors="replace")
            i += 1
    return bytes(out)


def main(path):
    parts = re.split(r"^@@$", open(path, encoding="utf-8", errors="replace").read(), flags=re.M)
    if len(parts) < 7:
        sys.exit(f"expected 7 sections, got {len(parts)} — was the whole command run?")
    pe = first_dict(plist(parts[0]))
    opts = first_dict(plist(parts[1]))
    disk = plist(parts[4]) or {}
    lines = [l.strip() for l in parts[6].strip().splitlines()]
    version, build, darwin, hw_model = (lines + ["", "", "", ""])[:4]

    serial = as_str(pe.get("IOPlatformSerialNumber"))
    uuid = as_str(pe.get("IOPlatformUUID"))
    board = as_str(pe.get("board-id"))
    product = as_str(pe.get("product-name")) or hw_model
    rom = as_bytes(pe.get(f"{GUID}:ROM")) or as_bytes(opts.get(f"{GUID}:ROM")) or nvram_value(parts[2].strip())
    mlb = as_str(pe.get(f"{GUID}:MLB")) or as_str(pe.get("mlb-serial-number")) or as_str(opts.get(f"{GUID}:MLB")) \
        or nvram_value(parts[3].strip()).decode(errors="replace").rstrip("\0")
    mac = bytes(int(x, 16) for x in parts[5].strip().split(":")) if re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", parts[5].strip()) else b""
    enc = {k: as_bytes(pe.get(k)) for k in ("Gq3489ugfi", "Fyp98tpgj", "kbjfrfpoJU", "oycqAZloTNDm", "abKPld1EcMni")}

    missing = [n for n, v in (("serial", serial), ("platform UUID", uuid), ("ROM", rom), ("MLB", mlb), ("MAC", mac if len(mac) == 6 else b"")) if not v]
    if missing:
        sys.exit("missing: " + ", ".join(missing))

    arr = lambda b: list(b)  # the bridge expects byte arrays as JSON number lists
    key = {
        "inner": {
            "product_name": product, "io_mac_address": arr(mac), "platform_serial_number": serial,
            "platform_uuid": uuid, "root_disk_uuid": as_str(disk.get("VolumeUUID")), "board_id": board,
            "os_build_num": build, "platform_serial_number_enc": arr(enc["Gq3489ugfi"]),
            "platform_uuid_enc": arr(enc["Fyp98tpgj"]), "root_disk_uuid_enc": arr(enc["kbjfrfpoJU"]),
            "rom": arr(rom), "rom_enc": arr(enc["oycqAZloTNDm"]), "mlb": mlb, "mlb_enc": arr(enc["abKPld1EcMni"]),
        },
        "version": version, "protocol_version": 1660, "device_id": uuid.upper(),
        "icloud_ua": f"com.apple.iCloudHelper/282 CFNetwork/1568.100.1 Darwin/{darwin}",
        "aoskit_version": "com.apple.AOSKit/282 (com.apple.accountsd/113)",
    }
    print(base64.b64encode(json.dumps(key, separators=(",", ":")).encode()).decode())
    print(f"model {product}, macOS {version} ({build}), ROM {len(rom)} bytes, MLB {len(mlb)} chars, "
          f"encrypted fields: {'yes' if enc['Gq3489ugfi'] else 'no'}", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "imessage-hw.txt")
