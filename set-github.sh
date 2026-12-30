#!/bin/bash
# Turn on real GitHub sign-in: asks for the OAuth app's two keys, saves them in .env, and updates LabSpace.
set -euo pipefail
cd "$(dirname "$0")"

read -rp "Client ID: " id
read -rsp "Client secret (stays hidden while you paste): " secret
echo
id=${id//[[:space:]]/}; secret=${secret//[[:space:]]/}
if [[ ! $id =~ ^[A-Za-z0-9._-]{10,}$ || ! $secret =~ ^[A-Za-z0-9_]{30,}$ ]]; then
  echo "That doesn't look like a client ID and a client secret. Nothing was changed."
  exit 1
fi

umask 077  # only you can read the file
[ -e .env ] || cp .env.example .env
{ grep -vE '^GITHUB_CLIENT_(ID|SECRET)=' .env; printf 'GITHUB_CLIENT_ID=%s\nGITHUB_CLIENT_SECRET=%s\n' "$id" "$secret"; } > .env.new
mv .env.new .env
echo "Saved."
./start.sh
