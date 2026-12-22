#!/usr/bin/env bash
# Let GitHub Actions deploy Kairos to AWS (docs/DEPLOY.md § 16). Safe to run again: it sets the same things.
#
# No key is stored on GitHub. AWS trusts GitHub's own sign-in, for this one repository and only for a job in its
# Production environment, which only the main branch may use. Nobody approves a run (the owner's choice), so whoever can
# push to main can deploy. The role has no right of its own to the tables, the files or the users, but it reads every
# live setting and replaces the code that reaches them. It cannot change what any role may do.
#
# Needs: AWS credentials that may manage IAM, and `gh` signed in as the repository's owner.
# Usage: tools/github_access.sh SERVER_INSTANCE_ID
set -euo pipefail
# shellcheck source=tools/_deploy_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/_deploy_common.sh"
cd "$ROOT"
[ $# -eq 1 ] || { sed -n '2,11p' "$0"; exit 1; }
SERVER_ID=$1 ROLE=kairos-github-deploy
A=$(aws sts get-caller-identity --query Account --output text)
R=$AWS_REGION
repo=$(gh repo view --json nameWithOwner -q .nameWithOwner)

provider="arn:aws:iam::$A:oidc-provider/token.actions.githubusercontent.com"
aws iam get-open-id-connect-provider --open-id-connect-provider-arn "$provider" > /dev/null 2>&1 ||
  aws iam create-open-id-connect-provider --url https://token.actions.githubusercontent.com --client-id-list sts.amazonaws.com > /dev/null

# The name GitHub gives this repository includes its number, so a new one with the same name gets no access.
subject="$(gh api "repos/$repo/actions/oidc/customization/sub" -q .sub_claim_prefix):environment:Production"
trust=$(cat <<JSON
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Federated":"$provider"},"Action":"sts:AssumeRoleWithWebIdentity",
"Condition":{"StringEquals":{"token.actions.githubusercontent.com:aud":"sts.amazonaws.com","token.actions.githubusercontent.com:sub":"$subject"}}}]}
JSON
)
if aws iam get-role --role-name "$ROLE" > /dev/null 2>&1; then
  aws iam update-assume-role-policy --role-name "$ROLE" --policy-document "$trust"
else
  aws iam create-role --role-name "$ROLE" --assume-role-policy-document "$trust" > /dev/null
fi

roles="\"arn:aws:iam::$A:role/kairos-lambda\",\"arn:aws:iam::$A:role/kairos-connector\",\"arn:aws:iam::$A:role/kairos-wake\",\"arn:aws:iam::$A:role/kairos-wake-copies\""
aws iam put-role-policy --role-name "$ROLE" --policy-name "$ROLE" --policy-document "$(cat <<JSON
{"Version":"2012-10-17","Statement":[
{"Sid":"ReadSettings","Effect":"Allow","Action":["ssm:GetParameter","ssm:GetParametersByPath"],"Resource":"arn:aws:ssm:$R:$A:parameter/kairos/*"},
{"Sid":"RecordDeploys","Effect":"Allow","Action":"ssm:PutParameter","Resource":"arn:aws:ssm:$R:$A:parameter/kairos/deployed/*"},
{"Sid":"ReachTheServer","Effect":"Allow","Action":"ssm:StartSession","Resource":["arn:aws:ec2:$R:$A:instance/$SERVER_ID","arn:aws:ssm:$R::document/AWS-StartSSHSession"]},
{"Sid":"OneMinuteKey","Effect":"Allow","Action":"ec2-instance-connect:SendSSHPublicKey","Resource":"arn:aws:ec2:$R:$A:instance/$SERVER_ID","Condition":{"StringEquals":{"ec2:osuser":"ubuntu"}}},
{"Sid":"Functions","Effect":"Allow","Action":["lambda:GetFunction","lambda:GetFunctionConfiguration","lambda:GetFunctionUrlConfig","lambda:UpdateFunctionCode","lambda:UpdateFunctionConfiguration","lambda:PutFunctionConcurrency","lambda:InvokeFunction"],"Resource":"arn:aws:lambda:$R:$A:function:kairos-*"},
{"Sid":"Libraries","Effect":"Allow","Action":["lambda:GetLayerVersion","lambda:PublishLayerVersion","lambda:DeleteLayerVersion"],"Resource":["arn:aws:lambda:$R:$A:layer:kairos-*","arn:aws:lambda:$R:$A:layer:kairos-*:*"]},
{"Sid":"ListLibraries","Effect":"Allow","Action":"lambda:ListLayerVersions","Resource":"*"},
{"Sid":"Logs","Effect":"Allow","Action":["logs:CreateLogGroup","logs:PutRetentionPolicy"],"Resource":"arn:aws:logs:$R:$A:log-group:/aws/lambda/kairos-*"},
{"Sid":"Wake","Effect":"Allow","Action":["scheduler:GetSchedule","scheduler:UpdateSchedule"],"Resource":"arn:aws:scheduler:$R:$A:schedule/default/kairos-wake"},
{"Sid":"ReadRoles","Effect":"Allow","Action":["iam:GetRole","iam:GetRolePolicy"],"Resource":[$roles]},
{"Sid":"KeepRoles","Effect":"Allow","Action":"iam:PassRole","Resource":[$roles],"Condition":{"StringEquals":{"iam:PassedToService":["lambda.amazonaws.com","scheduler.amazonaws.com"]}}},
{"Sid":"Website","Effect":"Allow","Action":["amplifygen3:Get*","amplifygen3:List*","amplifygen3:CreateSourceUpload","amplifygen3:CreateDeployment"],"Resource":"*"}
]}
JSON
)"

# Only main may use the environment that the trust above names. An empty list of reviewers: no approval.
gh api -X PUT "repos/$repo/environments/Production" --input - > /dev/null <<< "{\"reviewers\":[],\"deployment_branch_policy\":{\"protected_branches\":false,\"custom_branch_policies\":true}}"
gh api "repos/$repo/environments/Production/deployment-branch-policies" -q '.branch_policies[].name' | grep -qx main ||
  gh api -X POST "repos/$repo/environments/Production/deployment-branch-policies" -f name=main -f type=branch > /dev/null
gh secret set AWS_DEPLOY_ROLE -R "$repo" --env Production --body "arn:aws:iam::$A:role/$ROLE"
gh secret set AWS_SERVER_ID -R "$repo" --env Production --body "$SERVER_ID"
echo "GitHub may deploy: $subject"
