#!/usr/bin/env bash
# Deploy this working tree to the EC2 backend, the way that was proven on the first security rollout.
#
#   make deploy-backend               # asks for confirmation; a push to main runs it on GitHub (deploy.yml)
#   tools/deploy_backend.sh --yes     # no prompt
#   tools/deploy_backend.sh --files   # copy files only (docs, tools, compose): no rebuild, no restart
#
# Steps: build and check the Lambda packages, back up the server tree (without any .env file) and tag the
# running images, rsync, write the server's .env from Parameter Store (tools/settings.sh), rebuild and
# restart with `make prod`, restart OPA and Caddy (`make prod` does not pick up their files, see
# docs/status.md Known Pitfalls), update the API and connector on Lambda, verify, then prune: only the
# newest $KEEP backups and rollback images stay, and build cache unused for a week goes.
#
# Rollback, server: re-tag the `rollback-*` images and restore the backup directory it prints with
#   rsync -a --delete --exclude .env --exclude '.env.bak*' ~/kairos.bak-<TS>/ ~/kairos/
# which keeps the server's current .env. Never move the backup over ~/kairos: it holds no .env.
# Roll Lambda back first: a newer API can queue work that an older worker refuses.
# Rollback, Lambda: check out the earlier commit, then tools/lambda_package.sh and tools/lambda_deploy.sh.
#
# Needs: the `kairos-ssm` Session Manager alias (docs/DEPLOY.md) and the key at $SSH_KEY, or, without
# the alias, SSH on port 22 open to your current IP in the security group; Docker here, and the AWS
# credentials tools/lambda_deploy.sh names.
set -euo pipefail
# shellcheck source=tools/_deploy_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/_deploy_common.sh"
cd "$ROOT"
KEEP=3 # deploy backups and rollback images kept on the server

if [ "${1:-}" = "--files" ]; then
  remote true || { echo "cannot reach $SERVER over SSH: check the kairos-deploy AWS profile (Session Manager), or open port 22 to your IP" >&2; exit 2; }
  rsync "${RSYNC_FLAGS[@]}" "${RSYNC_EXCLUDES[@]}" -e "ssh ${SSH_OPTS[*]}" ./ "$SERVER:~/kairos/"
  echo "files copied, nothing rebuilt or restarted. If backend code, the Caddyfile or a policy changed, use --yes instead."
  exit 0
fi

if [ "${1:-}" != "--yes" ]; then
  echo "This rebuilds and restarts the live backend ($SERVER). The API is briefly unavailable."
  echo "After a healthy deploy it permanently deletes all but the newest $KEEP backups and rollback images."
  read -r -p "Type 'deploy' to continue: " ok; [ "$ok" = "deploy" ] || { echo "aborted"; exit 1; }
fi

remote true || { echo "cannot reach $SERVER over SSH: check the kairos-deploy AWS profile (Session Manager), or open port 22 to your IP" >&2; exit 2; }
for k in MOC_WEBHOOK_SECRET CONNECTOR_SHARED_SECRET; do
  remote "grep -q '^$k=' ~/kairos/.env" || { echo "server .env is missing $k: the API or connector would refuse to start" >&2; exit 3; }
done

HASH=$(backend_hash) # before the build: an edit made during it must read as drift
echo "1/8 build and check the Lambda packages (nothing live is touched yet)"
tools/lambda_package.sh

TS=$(date +%Y%m%d-%H%M%S)
echo "2/8 backup ~/kairos.bak-$TS and tag rollback images"
remote "rsync -a --exclude .env --exclude '.env.bak*' ~/kairos/ ~/kairos.bak-$TS/ && docker tag kairos-backend:local kairos-backend:rollback-$TS &&
  if docker image inspect kairos-connector:local > /dev/null 2>&1; then docker tag kairos-connector:local kairos-connector:rollback-$TS; fi"

echo "3/8 copy the code"
rsync "${RSYNC_FLAGS[@]}" "${RSYNC_EXCLUDES[@]}" -e "ssh ${SSH_OPTS[*]}" ./ "$SERVER:~/kairos/"

echo "4/8 write the server's .env from Parameter Store and validate the compose file with it"
tools/settings.sh server
remote "cd ~/kairos && docker compose -f docker-compose.yml --profile prod config -q"

echo "5/8 rebuild and restart (make prod)"
remote "cd ~/kairos && make prod > ~/deploy-$TS.log 2>&1" || { echo "make prod failed, log: ~/deploy-$TS.log on the server" >&2; exit 4; }

echo "6/8 restart Caddy, and OPA where it runs, so the new Caddyfile and policy load"
remote "docker ps -q --filter name=kairos-opa --filter name=kairos-caddy | xargs docker restart > /dev/null"

echo "7/8 update the API and the connector on Lambda"
tools/lambda_deploy.sh

echo "8/8 verify, then prune old backups, rollback images and build cache"
code=$(curl -s -m 20 --retry 40 --retry-delay 4 --retry-all-errors -f -o /dev/null -w '%{http_code}' "$API_URL/health/" || true)
[ "$code" = "200" ] || { echo "API health returned $code. Roll back: see the header of this script, backup ~/kairos.bak-$TS" >&2; exit 5; }

# 401 is the lock answering. Without it the API on Lambda has no search and cannot start a document's extraction.
code=$(curl -s -m 20 --retry 5 --retry-delay 4 --retry-connrefused -o /dev/null -w '%{http_code}' "https://es.$SERVER_HOST/" || true)
[ "$code" = "401" ] || { echo "the Elasticsearch address returned $code, not 401: check kairos-caddy and tools/store_access.sh" >&2; exit 5; }

# The API answering says nothing about the workers: one that crash-loops would still pass the check above.
bad=$(remote "docker ps -a --filter name=kairos- --format '{{.Names}} {{.Status}}' | grep -vE ' Up ' ; docker ps --filter name=kairos- --filter health=unhealthy --format '{{.Names}} unhealthy'" || true)
[ -z "$bad" ] || { printf 'these containers are not running:\n%s\nRoll back: see the header of this script, backup ~/kairos.bak-%s\n' "$bad" "$TS" >&2; exit 5; }

printf %s "$HASH" | store_put deployed backend

# Only after a healthy deploy, so a failed one never removes a rollback point. The [0-9] patterns
# leave hand-named backups and tags (kairos.bak-pre-security) alone.
# shortcut: keeps by age, so $KEEP failed deploys in a row age out the last good backup at the next
# healthy one; mark verified backups if that ever happens.
old="tail -n +$((KEEP + 1))"
remote "ls -1d ~/kairos.bak-[0-9]* | sort -r | $old | xargs -r -t rm -rf -- &&
  for repo in kairos-backend kairos-connector; do
    docker images \$repo --format '{{.Repository}}:{{.Tag}}' | grep ':rollback-[0-9]' | sort -r | $old | xargs -r docker rmi || exit 1
  done &&
  docker builder prune -f --filter until=168h" || echo "warning: cleanup failed; the deploy itself succeeded" >&2

echo "deployed. backup: ~/kairos.bak-$TS  rollback images: rollback-$TS"
echo "next: tools/sync_check.sh --deep"
