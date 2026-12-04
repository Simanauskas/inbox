#!/usr/bin/env bash
# Build the Mac-free iMessage bridge (imessage2) from source on this server, at a reviewed
# version, with sky's small patches (imessage2/*.patch: anisette server as a setting, plain
# ws:// to the private anisette container). Result: image local/imessage-rustpush:sky.
#   ./build-imessage2.sh            build (≈30 min, needs ~12 GB free disk)
set -euo pipefail
cd "$(dirname "$0")"
REPO=https://github.com/jasonlaguidice/imessage
COMMIT=4437cce   # reviewed 4 Dec 2026: v0.0.4, new FairPlay identity for IDS activation (68fe7f5) + Oct refactor; no new hosts. Before: 595ce7e (28 Nov)
SRC=${SRC:-$PWD/bridge-src/rustpush-imessage}   # source checkout, not in git
[ -d "$SRC/.git" ] || git clone -q "$REPO" "$SRC"
git -C "$SRC" fetch -q origin
git -C "$SRC" checkout -q -B sky "$COMMIT"
git -C "$SRC" -c user.email=sky@localhost -c user.name=sky am -q "$PWD"/imessage2/*.patch
DOCKER_BUILDKIT=1 docker build --build-arg BUILD_VERSION=sky --build-arg BUILD_COMMIT="$COMMIT" -t local/imessage-rustpush:sky "$SRC"
