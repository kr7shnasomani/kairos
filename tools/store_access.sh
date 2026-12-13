#!/usr/bin/env bash
# Open Elasticsearch and Temporal on the server to the API on AWS Lambda, and to nothing else
# (infra/caddy/stores, docs/DEPLOY.md § 18). Run it again to replace both keys, then tools/lambda_deploy.sh.
#
# It makes a password and a certificate, keeps both halves in Parameter Store (tools/settings.sh) and writes
# the server's half to its .env, then restarts Caddy (the site is away for a few seconds). Nothing is shown.
#
#   tools/store_access.sh --yes   # copy the compose file and infra/caddy first: tools/deploy_backend.sh --files
#   tools/store_access.sh --off   # close both addresses again
set -euo pipefail
# shellcheck source=tools/_deploy_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/_deploy_common.sh"
cd "$ROOT"

apply() { # write the server's .env, then restart Caddy with it
  tools/settings.sh server
  # Checked beside the running one first: a Caddy that cannot read its file takes the whole site down.
  # shellcheck disable=SC2016  # expanded by the server's shell
  remote 'set -e; cd ~/kairos; compose="docker compose -f docker-compose.yml --profile prod"
    $compose run --rm --no-deps -T kairos-caddy caddy validate --config /etc/caddy/Caddyfile < /dev/null > /dev/null 2>&1 ||
      { mv .env.bak .env; echo "Caddy refused the new settings; it still runs with the old ones" >&2; exit 4; }
    $compose up -d --no-deps kairos-caddy'
}

case "${1:-}" in
  --off) for k in STORES_ES_AUTH STORES_TEMPORAL_CERT; do store_put server "$k" < /dev/null; done; apply; echo "both addresses are closed"; exit 0 ;;
  --yes) ;;
  *) sed -n '2,11p' "$0"; exit 1 ;;
esac

remote 'test -d ~/kairos/infra/caddy/stores' || { echo "the server does not have infra/caddy/stores: run tools/deploy_backend.sh --files first" >&2; exit 2; }

pair=$(docker run --rm --network none --entrypoint sh kairos-backend:local -c '
  cd /tmp && openssl req -x509 -newkey ed25519 -nodes -subj /CN=kairos-api -days 3650 \
    -addext extendedKeyUsage=clientAuth -keyout key.pem -out cert.pem 2> /dev/null &&
  for f in cert key; do grep -v -- ----- $f.pem | tr -d "\n"; echo; done')
cert=$(sed -n 1p <<< "$pair") key=$(sed -n 2p <<< "$pair") password=$(openssl rand -hex 32)
[ -n "$cert" ] && [ -n "$key" ] || { echo "could not make the certificate" >&2; exit 3; }

host=$SERVER_HOST
put() { printf %s "$3" | store_put "$1" "$2"; }
put lambda ELASTICSEARCH_URL "https://es.$host:443"
put lambda ELASTICSEARCH_USERNAME kairos
put lambda ELASTICSEARCH_PASSWORD "$password"
put lambda TEMPORAL_ADDRESS "temporal.$host:443"
put lambda TEMPORAL_TLS_CERT "$cert"
put lambda TEMPORAL_TLS_KEY "$key"
put server STORES_ES_AUTH "$(printf 'kairos:%s' "$password" | base64 | tr -d '\n')"
put server STORES_TEMPORAL_CERT "$cert"
apply

echo "es.$host without the password: $(curl -s -m 60 --retry 8 --retry-all-errors -o /dev/null -w '%{http_code}' "https://es.$host/") (401 is right)"
echo "next: tools/lambda_deploy.sh"
