#!/usr/bin/env bash
# Deploy this working tree's website to AWS Amplify production.
#
#   make deploy-frontend            # asks for confirmation
#   tools/deploy_frontend.sh --yes
#   tools/deploy_frontend.sh --preview   # to the preview address instead; the live site is not touched
#
# Built here in Docker and uploaded finished, so a release uses next to none of Amplify's free processor hours.
# A push to main runs this on GitHub (.github/workflows/deploy.yml). Every address is baked in at build time, so a
# changed one needs this deploy. Needs: Docker and AWS credentials. Way back: docs/DEPLOY.md § 12.
set -euo pipefail
# shellcheck source=tools/_deploy_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/_deploy_common.sh"
cd "$ROOT"
TARGET=production; [ "${1:-}" != --preview ] || TARGET=preview
# `aws amplifygen3` is newer than most installed CLIs, so it runs from this image.
CLI=amazon/aws-cli:2.43.7@sha256:7c55c4b0a46756763006bc78766dcbcbb30f1642f26a5ec73b31af255bff12bd

# The live site's own values, all public (the browser gets them): tools/settings.sh set NAME website
live=$(store_read website)
setting() { sed -n "s/^$1=//p" <<< "$live" | sed 's/^""$//'; } # a blank one is stored as ""
NEXT_PUBLIC_DEMO_EMAIL=$(setting NEXT_PUBLIC_DEMO_EMAIL)
NEXT_PUBLIC_DEMO_PASSWORD=$(setting NEXT_PUBLIC_DEMO_PASSWORD)
[ -n "$NEXT_PUBLIC_DEMO_EMAIL" ] && [ -n "$NEXT_PUBLIC_DEMO_PASSWORD" ] || { echo "the demo login is missing from Parameter Store: the demo button would disappear" >&2; exit 2; }
NEXT_PUBLIC_GA_ID=$(setting NEXT_PUBLIC_GA_ID) # missing: visits are not counted
export NEXT_PUBLIC_DEMO_EMAIL NEXT_PUBLIC_DEMO_PASSWORD NEXT_PUBLIC_GA_ID
storage=$(aws ssm get-parameter --name /kairos/server/S3_VAULT_HOST --with-decryption --query Parameter.Value --output text)
[[ "$storage" == *.amazonaws.com ]] || { echo "S3_VAULT_HOST is missing from Parameter Store: large uploads would fail" >&2; exit 2; }

if [ "$TARGET" = production ] && [ "${1:-}" != "--yes" ]; then
  echo "This replaces the live site at $WEB_URL with the frontend in this working tree."
  read -r -p "Type 'deploy' to continue: " ok; [ "$ok" = "deploy" ] || { echo "aborted"; exit 1; }
fi

HASH=$(frontend_hash) # before the build: an edit made during it must read as drift
OUT=$(mktemp -d); trap 'rm -rf "$OUT"' EXIT
docker build --quiet --target amplify --build-context docs=docs --output "type=local,dest=$OUT" \
  --build-arg "NEXT_PUBLIC_API_URL=$API_URL" --build-arg "NEXT_PUBLIC_STORAGE_URL=https://$storage" \
  --build-arg NEXT_PUBLIC_AUTH_STRICT=true --build-arg NEXT_PUBLIC_DEMO_EMAIL --build-arg NEXT_PUBLIC_DEMO_PASSWORD \
  --build-arg NEXT_PUBLIC_GA_ID frontend
eval "$(aws configure export-credentials --format env)"
upload() { docker run --rm -e CI=true -e AWS_AMPLIFY_TELEMETRY=0 -e AWS_REGION -e AWS_PAGER= -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY \
  -e AWS_SESSION_TOKEN -v "$OUT:/aws:ro" "$CLI" amplifygen3 deploy --app kairos --env "$TARGET" --prebuilt /aws; }
# The CLI gives an upload about 14 seconds, so a slow moment on the line is worth another try.
upload || upload || upload
[ "$TARGET" = production ] || exit 0
printf %s "$HASH" | store_put deployed website

echo "recorded frontend hash $HASH. next: tools/sync_check.sh"
