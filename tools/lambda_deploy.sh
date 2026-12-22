#!/usr/bin/env bash
# Create or update the Lambda copies of the API (with OPA) and the Go connector from dist/lambda
# (docs/DEPLOY.md § 18). Safe to run again: it changes only what differs.
#
# Both addresses start private: they answer only requests signed by this AWS account. `--open` lets anyone
# call them (the API checks sign-in, the connector its shared secret) and `--close` undoes that; without
# either they stay as they are. The EC2 server, the website and the stores are not touched. The settings go from Parameter Store
# (tools/settings.sh) straight into Lambda, never onto this disk or the screen.
#
# Needs: tools/lambda_package.sh run first, and AWS credentials that may read Parameter Store and manage
# Lambda, IAM roles, logs and schedules.
# Usage: tools/lambda_deploy.sh [--open|--close]

set -euo pipefail
# shellcheck source=tools/_deploy_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/_deploy_common.sh"
cd "$ROOT"
OUT=dist/lambda
case "${1:-}" in --open) AUTH=NONE ;; --close) AUTH=AWS_IAM ;; "") AUTH="" ;; *) sed -n '2,16p' "$0"; exit 1 ;; esac
[ -f "$OUT/source.sha" ] || { echo "run tools/lambda_package.sh first" >&2; exit 2; }
store_read lambda | grep '^ELASTICSEARCH_PASSWORD=' > /dev/null || { echo "the store keys are missing from Parameter Store: run tools/store_access.sh first" >&2; exit 2; }
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
ARN="arn:aws:lambda:$AWS_REGION:$ACCOUNT"

role() { # name, service that uses it, ARN pattern it must come from, policy
  local trust
  trust=$(printf '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"%s"},"Action":"sts:AssumeRole","Condition":{"StringEquals":{"aws:SourceAccount":"%s"},"ArnLike":{"aws:SourceArn":"%s"}}}]}' "$2" "$ACCOUNT" "$3")
  if ! aws iam get-role --role-name "$1" > /dev/null 2>&1; then
    aws iam create-role --role-name "$1" --assume-role-policy-document "$trust" --query Role.Arn --output text
    aws iam wait role-exists --role-name "$1"
    NEW_ROLE=1
  fi
  # Written only when it differs: GitHub's role may read these policies, never change them.
  aws iam get-role-policy --role-name "$1" --policy-name "$1" --query PolicyDocument --output json 2> /dev/null |
    python3 -I -c 'import json, sys; sys.exit(json.load(sys.stdin) != json.loads(sys.argv[1]))' "$4" 2> /dev/null ||
    aws iam put-role-policy --role-name "$1" --policy-name "$1" --policy-document "$4"
}

layer() { # name; prints the version to use, publishing one only when the file changed
  local hash latest
  hash=$(openssl dgst -sha256 -binary "$OUT/layer-$1.zip" | base64)
  latest=$(aws lambda list-layer-versions --layer-name "kairos-$1" --query 'LayerVersions[0].LayerVersionArn' --output text)
  if [ "$latest" != None ] &&
    [ "$(aws lambda get-layer-version-by-arn --arn "$latest" --query Content.CodeSha256 --output text)" = "$hash" ]; then
    echo "$latest"
  else
    aws lambda publish-layer-version --layer-name "kairos-$1" --zip-file "fileb://$OUT/layer-$1.zip" \
      --compatible-architectures arm64 --query LayerVersionArn --output text
  fi
}

docker image inspect kairos-backend:local > /dev/null 2>&1 || docker build --quiet --tag kairos-backend:local backend > /dev/null
settings() { # function; the live settings as JSON, on a pipe only. A lambda one replaces the server's
  { store_read server && store_read lambda && store_read website && echo "FASTAPI_URL=$API_URL"; } | docker run --rm -i --network none -v "$ROOT/infra/lambda:/lambda:ro" \
    -v "$ROOT/backend:/app:ro" -e APP_ENV=development -e PYTHONPATH=/app --entrypoint python kairos-backend:local /lambda/settings.py "$1"
}

deploy() { # name, runtime, handler, memory, seconds, URL mode, role, layers...
  local name="kairos-$1" zip="fileb://$OUT/$1.zip" config env
  env=$(settings "$1") # before anything changes, so a failure leaves the function as it was
  config=(--function-name "$name" --runtime "$2" --handler "$3" --memory-size "$4" --timeout "$5"
    --description "source $(cat "$OUT/source.sha")" --role "arn:aws:iam::$ACCOUNT:role/$7" --environment file:///dev/stdin --layers "${@:8}")
  # The log group comes first, so nothing is kept for ever by default.
  aws logs create-log-group --log-group-name "/aws/lambda/$name" 2> /dev/null || true
  aws logs put-retention-policy --log-group-name "/aws/lambda/$name" --retention-in-days 14
  # --query on every call: the full reply repeats the settings.
  if aws lambda get-function --function-name "$name" --query Configuration.FunctionArn > /dev/null 2>&1; then
    # Settings and libraries first: for a few seconds visitors meet a mix, and the old code ignores a setting or
    # library it does not know, while new code without the ones it needs fails.
    printf %s "$env" | aws lambda update-function-configuration "${config[@]}" --query LastUpdateStatus --output text
    aws lambda wait function-updated-v2 --function-name "$name"
    # The description says which source is live (tools/sync_check.sh), so it must not name code that never arrived.
    aws lambda update-function-code --function-name "$name" --zip-file "$zip" --query CodeSize --output text > /dev/null || {
      aws lambda update-function-configuration --function-name "$name" --description "code upload failed" --query LastUpdateStatus --output text
      exit 5
    }
    aws lambda wait function-updated-v2 --function-name "$name"
  else
    printf %s "$env" | aws lambda create-function "${config[@]}" --architectures arm64 --zip-file "$zip" --query State --output text
    aws lambda wait function-active-v2 --function-name "$name"
    aws lambda create-function-url-config --function-name "$name" --auth-type AWS_IAM --invoke-mode "$6" --query AuthType --output text
  fi
  [ -z "$AUTH" ] || access "$name"
  aws lambda get-function-url-config --function-name "$name" --query '[FunctionUrl,AuthType]' --output text
}

access() { # function; a public address needs both permissions, each limited to calls through the address
  aws lambda remove-permission --function-name "$1" --statement-id public-url 2> /dev/null || true
  aws lambda remove-permission --function-name "$1" --statement-id public-url-invoke 2> /dev/null || true
  if [ "$AUTH" = NONE ]; then
    aws lambda add-permission --function-name "$1" --statement-id public-url --principal '*' \
      --action lambda:InvokeFunctionUrl --function-url-auth-type NONE > /dev/null
    aws lambda add-permission --function-name "$1" --statement-id public-url-invoke --principal '*' \
      --action lambda:InvokeFunction --invoked-via-function-url > /dev/null
  fi
  aws lambda update-function-url-config --function-name "$1" --auth-type "$AUTH" > /dev/null
}

NEW_ROLE=0
role kairos-lambda lambda.amazonaws.com "$ARN:function:kairos-*" "$(printf '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":["logs:CreateLogStream","logs:PutLogEvents"],"Resource":"arn:aws:logs:%s:%s:log-group:/aws/lambda/kairos-*:*"},{"Effect":"Allow","Action":"dsql:DbConnect","Resource":"arn:aws:dsql:%s:%s:cluster/*"}]}' "$AWS_REGION" "$ACCOUNT" "$AWS_REGION" "$ACCOUNT")"
# The connector may only write its own log: it calls the API over the web, never AWS.
role kairos-connector lambda.amazonaws.com "$ARN:function:kairos-connector" "$(printf '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":["logs:CreateLogStream","logs:PutLogEvents"],"Resource":"arn:aws:logs:%s:%s:log-group:/aws/lambda/kairos-connector:*"}]}' "$AWS_REGION" "$ACCOUNT")"
role kairos-wake scheduler.amazonaws.com "arn:aws:scheduler:$AWS_REGION:$ACCOUNT:schedule-group/default" \
  "$(printf '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":"lambda:InvokeFunction","Resource":"%s:function:kairos-wake"}]}' "$ARN")"
role kairos-wake-copies lambda.amazonaws.com "$ARN:function:kairos-wake" "$(printf '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":["logs:CreateLogStream","logs:PutLogEvents"],"Resource":"arn:aws:logs:%s:%s:log-group:/aws/lambda/kairos-wake:*"},{"Effect":"Allow","Action":"lambda:InvokeFunction","Resource":"%s:function:kairos-api"}]}' "$AWS_REGION" "$ACCOUNT" "$ARN")"
if ((NEW_ROLE)); then sleep 15; fi # a new role takes a few seconds to reach Lambda

# One per line: on a shared line bash only notices the last one failing, and a function went on without its libraries.
ADAPTER=$(layer adapter)
NATIVE=$(layer native)
PYTHON=$(layer python)
OPA=$(layer opa)
deploy connector provided.al2023 bootstrap 256 30 BUFFERED kairos-connector "$ADAPTER"
# The API and the server's Celery worker call the connector there, so both read its address from the one list.
if [ "$AUTH" = NONE ]; then
  connector=$(aws lambda get-function-url-config --function-name kairos-connector --query FunctionUrl --output text)
  printf %s "${connector%/}" | store_put server GO_CONNECTOR_URL
elif [ "$AUTH" = AWS_IAM ]; then
  store_put server GO_CONNECTOR_URL < /dev/null
fi
deploy api python3.12 run.sh 1769 100 RESPONSE_STREAM kairos-lambda "$ADAPTER" "$NATIVE" "$PYTHON" "$OPA"

# A copy answers one request at a time and a browser sends six at once, so 30 is five people loading a page
# together. It also caps the cost of a flood. Redis is no limit: a copy holds a connection for a few ms only.
aws lambda put-function-concurrency --function-name kairos-api --reserved-concurrent-executions 30 --query ReservedConcurrentExecutions --output text
aws lambda put-function-concurrency --function-name kairos-connector --reserved-concurrent-executions 5 --query ReservedConcurrentExecutions --output text

# Every 5 minutes kairos-wake calls ten copies of the API at once, which keeps them, and Neo4j, ready.
python3 -I -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1], "w").write("infra/lambda/wake.py", "wake.py")' "$OUT/wake.zip"
aws logs create-log-group --log-group-name /aws/lambda/kairos-wake 2> /dev/null || true
aws logs put-retention-policy --log-group-name /aws/lambda/kairos-wake --retention-in-days 14
if aws lambda get-function --function-name kairos-wake --query Configuration.FunctionArn > /dev/null 2>&1; then
  aws lambda update-function-code --function-name kairos-wake --zip-file "fileb://$OUT/wake.zip" --query LastUpdateStatus --output text
else
  aws lambda create-function --function-name kairos-wake --runtime python3.12 --handler wake.handler --architectures arm64 \
    --memory-size 256 --timeout 60 --role "arn:aws:iam::$ACCOUNT:role/kairos-wake-copies" --zip-file "fileb://$OUT/wake.zip" --query State --output text
fi
aws lambda wait function-updated-v2 --function-name kairos-wake
if aws scheduler get-schedule --name kairos-wake > /dev/null 2>&1; then verb=update-schedule; else verb=create-schedule; fi
aws scheduler "$verb" --name kairos-wake --schedule-expression 'rate(5 minutes)' \
  --flexible-time-window Mode=OFF --query ScheduleArn --output text \
  --target "$(printf '{"Arn":"%s:function:kairos-wake","RoleArn":"arn:aws:iam::%s:role/kairos-wake","Input":"{}","RetryPolicy":{"MaximumRetryAttempts":0}}' "$ARN" "$ACCOUNT")"
# The same call as kairos-wake makes, so a copy that cannot start fails this script and not the next visitor.
failed=$(aws lambda invoke --function-name kairos-api --payload '{}' --cli-binary-format raw-in-base64-out --query FunctionError --output text /dev/null)
[ "$failed" = None ] || { echo "kairos-api does not start: aws logs tail /aws/lambda/kairos-api" >&2; exit 5; }

# Every library change leaves a version behind for good. The functions use the newest; two older ones stay beside it.
for name in adapter native python opa; do
  for old in $(aws lambda list-layer-versions --layer-name "kairos-$name" --query 'LayerVersions[3:].Version' --output text); do
    aws lambda delete-layer-version --layer-name "kairos-$name" --version-number "$old" ||
      echo "warning: kairos-$name version $old was not deleted; the deploy itself succeeded" >&2
  done
done
echo "done"
