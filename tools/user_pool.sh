#!/usr/bin/env bash
# Create the Cognito user pool that signs people in, and the access the API and the workers have to it
# (docs/DATABASE.md, Sign-in on Cognito). Safe to run again: an existing pool is left as it is.
#
# Only an administrator can add a user, and only the API can sign one in: the client has a secret, and its one
# sign-in flow needs the API's AWS identity, so nobody can guess passwords around the API's limit. A user's name
# in the pool is their Kairos id; they sign in with their email. Role and site are fields no user can change.
#
# Usage: tools/user_pool.sh   then set the two names it prints
set -euo pipefail
# shellcheck source=tools/_deploy_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/_deploy_common.sh"
NAME=kairos

pool=$(aws cognito-idp list-user-pools --max-results 60 --query "UserPools[?Name=='$NAME'].Id | [0]" --output text)
if [ "$pool" = None ]; then
  pool=$(aws cognito-idp create-user-pool --pool-name "$NAME" --user-pool-tier ESSENTIALS --deletion-protection ACTIVE \
    --alias-attributes email --auto-verified-attributes email --username-configuration CaseSensitive=false \
    --mfa-configuration OFF --admin-create-user-config AllowAdminCreateUserOnly=true \
    --account-recovery-setting 'RecoveryMechanisms=[{Name=admin_only,Priority=1}]' \
    --policies 'PasswordPolicy={MinimumLength=12}' \
    --schema Name=role,AttributeDataType=String,Mutable=true Name=site_id,AttributeDataType=String,Mutable=true \
    --query UserPool.Id --output text)
fi
client=$(aws cognito-idp list-user-pool-clients --user-pool-id "$pool" --query "UserPoolClients[?ClientName=='$NAME-api'].ClientId | [0]" --output text)
if [ "$client" = None ]; then
  # Tokens: an hour, and a refresh token that is replaced on each use. The old one works
  # for another minute, for two tabs that refresh together or an answer that was lost on the way.
  client=$(aws cognito-idp create-user-pool-client --user-pool-id "$pool" --client-name "$NAME-api" --generate-secret \
    --explicit-auth-flows ALLOW_ADMIN_USER_PASSWORD_AUTH --prevent-user-existence-errors ENABLED --enable-token-revocation \
    --refresh-token-rotation Feature=ENABLED,RetryGracePeriodSeconds=60 \
    --id-token-validity 60 --access-token-validity 60 --refresh-token-validity 30 \
    --token-validity-units IdToken=minutes,AccessToken=minutes,RefreshToken=days \
    --read-attributes email --write-attributes locale --query UserPoolClient.ClientId --output text)
fi

echo "COGNITO_USER_POOL_ID=$pool"
echo "COGNITO_CLIENT_ID=$client"
# Last, because a new account has neither role until the first deploy: run this again after it.
allow() { # role, actions
  aws iam put-role-policy --role-name "$1" --policy-name kairos-users --policy-document "$(printf '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":[%s],"Resource":"arn:aws:cognito-idp:%s:%s:userpool/%s"}]}' \
    "$2" "$AWS_REGION" "$(aws sts get-caller-identity --query Account --output text)" "$pool")"
}
allow kairos-lambda '"cognito-idp:AdminInitiateAuth","cognito-idp:AdminGetUser","cognito-idp:ListUsers","cognito-idp:DescribeUserPoolClient"'
allow kairos-ec2-ssm '"cognito-idp:AdminGetUser","cognito-idp:ListUsers"'  # the workers print names; they sign nobody in
