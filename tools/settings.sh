#!/usr/bin/env bash
# Parameter Store holds the live settings; the server's .env is written from it, and Lambda gets the same
# list (tools/lambda_deploy.sh). docs/DEPLOY.md § 18. Prints names only, never a value.
#
#   /kairos/server/NAME   one line of the server's .env
#   /kairos/lambda/NAME   what a caller outside the server uses instead (store addresses and their keys)
#
#   /kairos/website/NAME  what the website build bakes in: the demo login and the Google Analytics id, all public
#
#   printf %s "$value" | tools/settings.sh set NAME   # change one; then `server`, and recreate the container
#   printf %s "$value" | tools/settings.sh set NAME website   # change one; then tools/deploy_frontend.sh
#   tools/settings.sh diff                            # names that differ between Parameter Store and the server
#   tools/settings.sh server                          # write the server's .env (the old one stays as .env.bak)
#   tools/settings.sh import                          # the other way round: take every line of the server's .env
set -euo pipefail
# shellcheck source=tools/_deploy_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/_deploy_common.sh"

server_env() { remote 'cat ~/kairos/.env' | grep -E '^[A-Z][A-Z0-9_]*=' | sed -E 's/[[:space:]]+$//; s/^([A-Z0-9_]+)=$/\1=""/' | LC_ALL=C sort; }
names_that_differ() { { comm -3 <(server_env) <(store_read server) || true; } | tr -d '\t' | cut -d= -f1 | sort -u | tr '\n' ' '; }

case "${1:-}" in
  set)
    [[ "${2:-}" =~ ^[A-Z][A-Z0-9_]*$ ]] || { echo "usage: printf %s \"\$value\" | tools/settings.sh set NAME" >&2; exit 1; }
    case "${3:-server}" in
      server) store_put server "$2"; echo "stored $2; next: tools/settings.sh server" ;;
      website) store_put website "$2"; echo "stored $2; next: tools/deploy_frontend.sh" ;;
      *) echo "no such list: $3" >&2; exit 1 ;;
    esac ;;
  diff) echo "differ: $(names_that_differ)" ;;
  import)
    server_env | while IFS= read -r line; do printf %s "${line#*=}" | store_put server "${line%%=*}"; done
    echo "stored; still different: $(names_that_differ)" ;;
  server)
    changed=$(names_that_differ)
    [ -n "$changed" ] || { echo "the server's .env already matches"; exit 0; }
    lines=$(store_read server)
    # An empty or partial answer must never become the server's settings.
    for k in APP_ENV INTERNAL_API_KEY DSQL_ENDPOINT NEO4J_URI QDRANT_URL; do
      grep -qE "^$k=..*" <<< "$lines" || { echo "Parameter Store has no $k: nothing was written" >&2; exit 3; }
    done
    printf '# Written by tools/settings.sh from Parameter Store. A change made here is lost at the next deploy.\n%s\n' "$lines" |
      remote 'set -e; umask 077; cd ~/kairos; cat > .env.new
        docker compose -f docker-compose.yml --profile prod --env-file .env.new config -q || { rm .env.new; exit 4; }
        cp -p .env .env.bak; mv .env.new .env'
    echo "wrote the server's .env; changed: $changed" ;;
  *) sed -n '2,16p' "$0"; exit 1 ;;
esac
