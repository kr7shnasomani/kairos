#!/usr/bin/env bash
# Shared settings for tools/sync_check.sh, tools/deploy_backend.sh and tools/deploy_frontend.sh.
# Sourced, never run. One place for the host, the key and the rsync excludes, so the drift check
# and the deploy can never disagree about which files count.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SSH_KEY="${KAIROS_SSH_KEY:-$HOME/.ssh/kairos-aws.pem}"
# The `kairos-ssm` SSH alias (Session Manager, no open port, no IP rule; docs/DEPLOY.md) when this
# machine defines it, else direct SSH to the public host, which needs port 22 open to your IP.
if ssh -G kairos-ssm 2>/dev/null | grep -qi '^proxycommand '; then _default_server=kairos-ssm
else _default_server=ubuntu@kairos-deterium.duckdns.org; fi
SERVER="${KAIROS_SERVER:-$_default_server}"
SERVER_HOST=kairos-deterium.duckdns.org       # Caddy on the server; es. and temporal. in front of it are the stores
API_URL="${KAIROS_API_URL:-https://7klqqlekq5wzsllzoxg5sdixia0jxcrf.lambda-url.ap-south-1.on.aws}" # the API the website calls, on Lambda; on the server it is https://$SERVER_HOST
WEB_URL="${KAIROS_WEB_URL:-https://kairos.deterium.xyz}"
SSH_OPTS=(-i "$SSH_KEY" -o BatchMode=yes -o ConnectTimeout=20)

# Everything the backend server must NOT receive: the frontend (Amplify hosts it), git history, local
# tooling, the dev compose override, and every .env (the server keeps its own).
RSYNC_EXCLUDES=(
  --exclude '.git' --exclude 'frontend' --exclude 'node_modules' --exclude '__pycache__'
  --exclude '.pytest_cache' --exclude '.ruff_cache' --exclude '.claude'
  --exclude 'docker-compose.override.yml' --exclude '/dist'
  --exclude '.env' --exclude '.env.bak' --exclude '.env.bak.*' --exclude '.DS_Store'
)

# No times: a file on the server then dates from when it changed there, whoever deployed it.
RSYNC_FLAGS=(-az --no-times --checksum --delete)

remote() { ssh "${SSH_OPTS[@]}" "$SERVER" "$@"; }

# The live settings in AWS Parameter Store (tools/settings.sh). Parameter Store refuses an empty value, so a
# blank setting is stored as "", which both docker compose and dotenv read as blank.
export AWS_REGION="${AWS_REGION:-ap-south-1}" AWS_PAGER=""
store_put() { # server|lambda|website|deployed, NAME, value on stdin
  local value; value=$(cat)
  printf %s "${value:-\"\"}" | aws ssm put-parameter --name "/kairos/$1/$2" --type SecureString --value file:///dev/stdin \
    --overwrite --query Version --output text > /dev/null
}
store_read() { # server|lambda|website; NAME=value lines
  aws ssm get-parameters-by-path --path "/kairos/$1" --with-decryption --query 'Parameters[].[Name,Value]' --output text |
    sed -e "s|^/kairos/$1/||" -e $'s|\t|=|' | LC_ALL=C sort
}

# A hash of every file under the given paths (tracked or not, minus ignored). A file deleted but not
# committed is still listed, and shasum failing on it stopped the deploy.
source_hash() {
  # shellcheck disable=SC2016  # expanded by the inner shell
  (cd "$ROOT" && git ls-files -co --exclude-standard -z "$@" |
    xargs -0 sh -c 'for f do [ ! -f "$f" ] || printf "%s\0" "$f"; done' _ | xargs -0 shasum | shasum | cut -c1-12)
}
# Each with the scripts that deploy it, so an edit to one of those is a change to deploy too.
frontend_hash() { source_hash frontend docs tools/{_deploy_common,deploy_frontend}.sh; } # what the website is built from
backend_hash() { source_hash backend infra docker-compose.yml Makefile tools/{_deploy_common,deploy_backend,lambda_package,lambda_deploy,settings}.sh; } # what the server and Lambda are built from
lambda_hash() { source_hash backend/{api,workers,workflows,connectors,requirements.txt} infra/{lambda,policies}; } # what is in the Lambda zips
# What is live: each deploy records its hash, so GitHub and every machine see the same answer.
deployed() { # backend|website
  aws ssm get-parameter --name "/kairos/deployed/$1" --with-decryption --query Parameter.Value --output text 2> /dev/null || true
}
