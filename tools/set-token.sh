#!/bin/sh
# Run in the folder with compose.yaml and .env. Adds a Tempest token (tempestwx.com > Settings > Data Authorizations > Create Token) and restarts the page.
set -e
[ -f .env ] || { echo "Run this from the folder with compose.yaml and .env in it."; exit 1; }
printf 'Paste the Tempest token (it stays hidden): '
stty -echo; read -r token; stty echo; echo
case "$token" in *[!A-Za-z0-9-]*|'') echo "That doesn't look like a token. Nothing changed."; exit 1;; esac
umask 077
grep -v '^TEMPEST_TOKEN=' .env > .env.new
echo "TEMPEST_TOKEN=$token" >> .env.new
mv .env.new .env
docker compose up -d
echo "Done. Older history fills in over the next hours; progress is on the Station tab."
