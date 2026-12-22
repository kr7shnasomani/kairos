#!/usr/bin/env bash
# Create or update the CloudWatch alarms that email someone when the live site breaks (docs/DEPLOY.md § 14).
# Safe to run again: it sets the same things. Free: AWS allows 10 alarms and 1,000 emails a month.
#
# AWS sends the address a link once, and nothing arrives until it is clicked.
#
# Usage: tools/alarms.sh EMAIL SERVER_INSTANCE_ID
set -euo pipefail
# shellcheck source=tools/_deploy_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/_deploy_common.sh"
[ $# -eq 2 ] || { sed -n '2,7p' "$0"; exit 1; }

topic=$(aws sns create-topic --name kairos-alarms --query TopicArn --output text) # returns the same one if it exists
subscribed=$(aws sns list-subscriptions-by-topic --topic-arn "$topic" --query "length(Subscriptions[?Endpoint=='$1'])" --output text)
[ "$subscribed" != 0 ] || aws sns subscribe --topic-arn "$topic" --protocol email --notification-endpoint "$1" --output text

alarm() { # name, what the email says, namespace, metric, dimension, statistic, at least, 5-minute periods, when there is no data
  aws cloudwatch put-metric-alarm --alarm-name "$1" --alarm-description "$2" --namespace "$3" --metric-name "$4" --dimensions "$5" \
    --statistic "$6" --threshold "$7" --comparison-operator GreaterThanOrEqualToThreshold --period 300 --evaluation-periods "$8" \
    --treat-missing-data "$9" --alarm-actions "$topic" --ok-actions "$topic"
}
# kairos-wake calls ten copies every 5 minutes, so an API that cannot start shows here with no visitor on the site.
alarm kairos-api-crashes "The API crashes or cannot start. See: aws logs tail /aws/lambda/kairos-api" \
  AWS/Lambda Errors Name=FunctionName,Value=kairos-api Sum 3 1 notBreaching
alarm kairos-api-errors "The API answers visitors with server errors. See: aws logs tail /aws/lambda/kairos-api" \
  AWS/Lambda Url5xxCount Name=FunctionName,Value=kairos-api Sum 5 1 notBreaching
alarm kairos-connector-errors "The plant data connector fails. See: aws logs tail /aws/lambda/kairos-connector" \
  AWS/Lambda Url5xxCount Name=FunctionName,Value=kairos-connector Sum 1 1 notBreaching
# A stopped server sends no data, which counts as a failure. It does not see one container that stops: make sync-check does.
alarm kairos-server-down "The server for search and the workers fails its checks or is off (docs/DEPLOY.md, Operate)" \
  AWS/EC2 StatusCheckFailed "Name=InstanceId,Value=$2" Maximum 1 2 breaching
echo "alarms set"
