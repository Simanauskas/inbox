#!/usr/bin/env bash
# What the contacts service needs to write openable profiles onto iCloud cards, from the bridges'
# databases (which its container can't reach): Instagram usernames, and the numbers behind
# WhatsApp's hidden IDs. Writes data/contacts/profiles.json (the container's /state/profiles.json).
#   cron: 5 * * * *  cd /root/projects/inbox/server && bash contacts-profiles.sh >> data/contacts-profiles.log 2>&1
set -euo pipefail
cd "$(dirname "$0")"
q() { docker compose exec -T postgres psql -U synapse -d "$1" -tA -c "$2"; }
ig=$(q instagram "select coalesce(json_object_agg(id, metadata->>'username'), '{}') from ghost where coalesce(metadata->>'username','') <> ''")
lid=$(q whatsapp "select coalesce(json_object_agg(split_part(lid,'@',1), split_part(pn,'@',1)), '{}') from whatsmeow_lid_map where pn <> ''")
mkdir -p data/contacts
tmp=$(mktemp data/contacts/.profiles.XXXXXX)
printf '{"ig":%s,"lid":%s}\n' "$ig" "$lid" > "$tmp"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print("profiles:", len(d["ig"]), "Instagram usernames,", len(d["lid"]), "WhatsApp numbers")' "$tmp"
mv "$tmp" data/contacts/profiles.json
