#!/usr/bin/env bash
# Create or update the S3 bucket that holds the vault's files, and the access the API and the workers have to it
# (docs/DATABASE.md, Files on S3). Safe to run again: it sets the same things, and deletes nothing.
#
# The bucket is private and encrypted, refuses plain HTTP, and keeps every version of a file, so a deleted or
# replaced file can be brought back. The two roles can read, add and hide a file, never erase a version. Only the
# holding folder for big uploads is emptied, after a day. Object Lock is not set here: it can never be undone.
#
# Usage: tools/vault_bucket.sh BUCKET [WEBSITE...]   then set S3_VAULT_HOST to the address it prints
set -euo pipefail
# shellcheck source=tools/_deploy_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/_deploy_common.sh"
[ $# -gt 0 ] || { sed -n '2,10p' "$0"; exit 1; }
BUCKET=$1; shift
origins=$(printf '"%s",' "${@:-$WEB_URL}")

aws s3api head-bucket --bucket "$BUCKET" > /dev/null 2>&1 ||
  aws s3api create-bucket --bucket "$BUCKET" --create-bucket-configuration "LocationConstraint=$AWS_REGION" --query Location --output text
aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled
aws s3api put-bucket-policy --bucket "$BUCKET" --policy "$(printf '{"Version":"2012-10-17","Statement":[{"Sid":"HttpsOnly","Effect":"Deny","Principal":"*","Action":"s3:*","Resource":["arn:aws:s3:::%s","arn:aws:s3:::%s/*"],"Condition":{"Bool":{"aws:SecureTransport":"false"}}}]}' "$BUCKET" "$BUCKET")"
aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET" --lifecycle-configuration '{"Rules":[
  {"ID":"empty-the-holding-folder","Status":"Enabled","Filter":{"Prefix":"uploads/"},"Expiration":{"Days":1},"NoncurrentVersionExpiration":{"NoncurrentDays":1}},
  {"ID":"unfinished-uploads","Status":"Enabled","Filter":{"Prefix":""},"AbortIncompleteMultipartUpload":{"DaysAfterInitiation":1}}]}' > /dev/null
# The browser sends a file over 4 MB straight here, on a one-time link.
aws s3api put-bucket-cors --bucket "$BUCKET" --cors-configuration \
  "{\"CORSRules\":[{\"AllowedOrigins\":[${origins%,}],\"AllowedMethods\":[\"PUT\"],\"AllowedHeaders\":[\"content-type\",\"if-none-match\"],\"MaxAgeSeconds\":3600}]}"
echo "S3_VAULT_HOST=$BUCKET.s3.$AWS_REGION.amazonaws.com"
# Last, because a new account has neither role until the first deploy: run this again after it.
for role in kairos-lambda kairos-ec2-ssm; do
  aws iam put-role-policy --role-name "$role" --policy-name kairos-vault --policy-document "$(printf '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":["s3:GetObject","s3:PutObject","s3:DeleteObject"],"Resource":"arn:aws:s3:::%s/*"},{"Effect":"Allow","Action":"s3:ListBucket","Resource":"arn:aws:s3:::%s"}]}' "$BUCKET" "$BUCKET")"
done
