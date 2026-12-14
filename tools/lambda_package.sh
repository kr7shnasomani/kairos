#!/usr/bin/env bash
# Build the AWS Lambda zip files (the API with OPA, and the Go connector) into dist/lambda, then check
# them: Lambda's size limits, and a start of each in Amazon's own Lambda image with one processor, a
# read-only disk and no network.
#
# Deploys nothing and needs no AWS account; tools/lambda_deploy.sh uploads the result.
# Usage: tools/lambda_package.sh

set -euo pipefail
# shellcheck source=tools/_deploy_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/_deploy_common.sh"
cd "$ROOT"

OUT=dist/lambda
NAME="kairos-lambda-check-$$"
BUILD=(docker build --quiet --platform linux/arm64 -f infra/lambda/Dockerfile --build-context lambda=infra/lambda
  --build-context policies=infra/policies --build-context connectors=backend/connectors)

rm -rf "$OUT"
hash=$(lambda_hash) # before the build: an edit made during it must read as drift
"${BUILD[@]}" --target zips --output "type=local,dest=$OUT" backend
for zip in "$OUT"/*.zip; do
  size=$(wc -c < "$zip")
  printf '%-18s %3d MB zipped\n' "$(basename "$zip")" $((size / 1000000))
  if ((size > 50000000)); then echo "over Lambda's 50 MB direct upload limit" >&2; exit 1; fi
done
total=$(cat "$OUT/unzipped-bytes")
echo "API unzipped: $((total / 1000000)) MB of 262"
if ((total > 262144000)); then echo "over Lambda's 250 MiB limit" >&2; exit 1; fi

trap 'docker rm -f "$NAME-api" "$NAME-connector" > /dev/null 2>&1; docker rmi "$NAME-api" "$NAME-connector" > /dev/null 2>&1' EXIT
# Neither function starts on default secrets outside development, so each gets a throwaway value.
FAKE=(-e DSQL_ENDPOINT=x.dsql.ap-south-1.on.aws -e S3_VAULT_HOST=x.s3.ap-south-1.amazonaws.com -e COGNITO_USER_POOL_ID=ap-south-1_x -e COGNITO_CLIENT_ID=x -e FASTAPI_URL=http://127.0.0.1:9)
for key in INTERNAL_API_KEY APP_SECRET_KEY NEO4J_PASSWORD MOC_WEBHOOK_SECRET CONNECTOR_SHARED_SECRET; do
  FAKE+=(-e "$key=check-only-$(openssl rand -hex 16)")
done

check() { # function, build stage
  "${BUILD[@]}" --target "$2" --tag "$NAME-$1" backend > /dev/null
  docker run -d --name "$NAME-$1" "${FAKE[@]}" --network none --read-only --tmpfs /tmp --user 1001 --cpus 1 \
    --memory 1769m --env-file "infra/lambda/$1.env" -e "AWS_LAMBDA_FUNCTION_NAME=kairos-$1" \
    -e AWS_LAMBDA_FUNCTION_TIMEOUT=100 "$NAME-$1" > /dev/null
  sleep 1
  # From a second container on the same network: the connector's image has no Python.
  docker run --rm -i "${FAKE[@]}" --network "container:$NAME-$1" --entrypoint python3 "$NAME-api" - "$1" < infra/lambda/check.py ||
    { docker logs "$NAME-$1" 2>&1 | tail -30 >&2; exit 1; }
}
check api check
check connector check-connector
echo "$hash" > "$OUT/source.sha" # last, so tools/lambda_deploy.sh refuses a package that failed a check
echo "packages ready in $OUT"
