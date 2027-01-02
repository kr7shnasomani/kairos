# Deploying Kairos

The website runs on AWS Amplify ([§12](#12-the-website-on-amplify)), and its API and the connector on AWS Lambda ([§18](#18-aws-lambda)).
Search and the background workers run on one AWS EC2 server. Both are in Mumbai (`ap-south-1`).

| To do this | Run |
|---|---|
| Deploy | Push to `main`. GitHub runs the checks, then deploys what changed ([§16](#16-deploy-on-push)) |
| See what is out of step | `make sync-check` |
| Deploy by hand, without GitHub | `make deploy-backend` (server and Lambda), `make deploy-frontend` (website) |
| Change a live setting | `printf %s "$value" \| tools/settings.sh set NAME`, then `make deploy-backend` |
| Open a shell on the server | `ssh kairos-ssm` ([§17](#17-ssh-without-an-ip-rule-session-manager)) |
| Read the API's log | `aws logs tail /aws/lambda/kairos-api --follow --region ap-south-1` |

**What each service costs, its free limit and how long it lasts: [§2](#2-services-limits-and-cost).** Sections 4 to 12 build the whole thing from nothing. Skip them for daily work.

1. [What runs where](#1-what-runs-where)
2. [Services, limits and cost](#2-services-limits-and-cost)
3. [Before you start](#3-before-you-start)
4. [Stop surprise charges](#4-stop-surprise-charges)
5. [Get an HTTPS name with DuckDNS](#5-get-an-https-name-with-duckdns)
6. [Launch the EC2 instance](#6-launch-the-ec2-instance)
7. [Prepare the server](#7-prepare-the-server)
8. [Copy the code](#8-copy-the-code)
9. [Production settings](#9-production-settings)
10. [Start the backend](#10-start-the-backend)
11. [Verify](#11-verify)
12. [The website on Amplify](#12-the-website-on-amplify)
13. [Never run on the server](#13-never-run-on-the-server)
14. [Operate](#14-operate) and [staying in sync](#14b-staying-in-sync)
15. [Troubleshooting](#15-troubleshooting)
16. [Deploy on push](#16-deploy-on-push)
17. [SSH without an IP rule (Session Manager)](#17-ssh-without-an-ip-rule-session-manager)
18. [AWS Lambda](#18-aws-lambda)

---

## 1. What runs where

```
Browser ──► https://kairos.deterium.xyz            AWS Amplify: Next.js website
   │
   └──────► Lambda: the API with OPA, and the Go connector
                 ├─ EC2, behind Caddy :443: Elasticsearch, Temporal (with its Postgres), two Temporal workers, Celery
                 └─ Aurora DSQL, Amazon S3, Redis Cloud, Amazon Cognito, Neo4j Aura, Qdrant Cloud, Grafana Cloud and the model providers (hosted)
```

| | |
|---|---|
| Website | Amplify app `kairos`. `https://kairos.amplify.app` serves the same deployment |
| Domain | `deterium.xyz`, registered at Gen.xyz. `kairos` is a `CNAME` to `kairos.amplify.app`; two more records prove ownership and must stay, because the certificate renews through them. The root domain is not configured |
| Server | EC2 `i-012800d81f549557b`, `t3a.medium`, Ubuntu 24.04, 30 GB gp3 |
| Address | Elastic IP `3.7.186.159`, DuckDNS name `kairos-deterium`. Caddy renews the Let's Encrypt certificate |
| Open ports | 80 and 443 only |
| API | A Lambda address: `API_URL` in `tools/_deploy_common.sh` |
| Running on the server | The 7 services `make prod` starts: Elasticsearch, Temporal and its Postgres, two Temporal workers, Celery, Caddy |

Elasticsearch stays on the server: it is small (about 900 MiB of memory), Elastic Cloud has no free tier, and without it
search loses exact tag and part-number matches.

`docker-compose.override.yml` is for local development only and is never copied to the server.

---

## 2. Services, limits and cost

Every outside service Kairos uses: what it does, what it costs, how much of its free allowance is used, and when it runs out.
**Checked on 20 December 2026.**

### In short

- **Running cost: $24.35 a month ($0.80 a day)**, all of it for one AWS server. An AWS credit pays it, so nothing is charged to the card today.
- **The credit lasts until about 11 April 2027.** Every other hosting service is inside a free allowance with room to spare.
- **Answers cost a little on top.** The main language model is paid per use, about $0.002 an answer ([Models](#models)). A free model takes over when its key is removed.
- **Size today:** a demonstration for about five people, 503 documents. Nothing here is sized for a working plant; that plan is in
  [`ARCHITECTURE.md` §7](./ARCHITECTURE.md#7-scalability-day-one-to-enterprise-scale).

### What ends, and when

| Date | What happens | What it means |
|---|---|---|
| About 11 April 2027 | The AWS credit is used up ($89.95 left, $0.80 a day) | The server is charged to the card: $24.35 a month, about $292 a year. The rest stays free |
| 14 September 2027 | Any AWS credit still left expires | Nothing, if it is used up by then |
| 16 October 2027 | The domain `deterium.xyz` expires | Renew it at Gen.xyz, or the website's address stops working |
| No date | The Nebius balance runs out | Answers move to the free NVIDIA model by themselves. The balance is shown only in the Nebius account |

The free allowances on this page have no end date. They start again every month, or last as long as the service is used.

### AWS

All in Mumbai (`ap-south-1`), on the Paid plan. Two budget alerts watch the spending ([§4](#4-stop-surprise-charges)).

| Service | What it does here | Free | Used | Past the limit |
|---|---|---|---|---|
| **EC2** `t3a.medium`, 30 GB disk, one public address | Elasticsearch, Temporal, Celery and the background workers | Nothing | $24.35 a month, from the credit | |
| **Lambda** | The API with its permission rules, and the plant data connector | 400,000 GB-seconds and 1 million requests a month | About 33% and 10%, nearly all of it the call that keeps copies ready | Billed. [How to stop a flood](#risks) |
| **Amplify** (Basic plan) | The website | 5 processor hours, 400 GB-hours of memory, 1 million requests, 100 GB sent a month | 40 processor seconds serve about 1,300 server calls, so about half a million fit | The site pauses until next month. It never bills |
| **Aurora DSQL** | The tables | 100,000 units of work (DPU) and 1 GB a month | About 11% and 3 MB | Billed: in the US, $8 per million units and $0.33 per GB a month. The Mumbai price is not confirmed |
| **S3** | The original files | 5 GB, through CloudFront's free plan | 0.05 GB | Billed. Uploads are charged apart, about $0.005 per 1,000 |
| **Cognito** | Sign-in | 10,000 people a month | 6 accounts | $0.015 a person |
| **Parameter Store and KMS** | The live settings, and the key that encrypts them | Settings free, 20,000 key requests a month | About 9,000 in December, mostly from deploys | $0.03 per 10,000 |
| **CloudWatch** | Logs, kept 7 to 14 days, and 4 alarms | 5 GB a month, 10 alarms | About 0.01 GB, 4 alarms | Billed |
| **SNS** | Emails the alarms | 1,000 emails a month | A few | Billed |

### Other hosting

| Service | What it does here | Plan and limit | Used | If the limit is reached, or it is left idle |
|---|---|---|---|---|
| **Neo4j Aura** Free | The knowledge graph | 200,000 nodes, 400,000 relationships | 1,769 and 3,940 (1%) | Pauses after 72 idle hours. Deleted for good after 30 paused days. The daily `uptime.yml` job queries it to prevent that |
| **Qdrant Cloud** Free | Document vectors for search by meaning | 1 GB memory, 4 GB disk; about 1 million vectors of 768 numbers | 503 vectors of 1,024 numbers. Two other projects share the cluster | Suspended after a week unused, deleted three weeks later. No job of its own keeps it awake |
| **Redis Cloud** Free | Cache, counters, job queue | 30 MB, 30 connections, one database | 4 MB, 12 connections | New connections or writes fail. The next plan is $5 a month. It has no encryption in transit and keeps nothing on disk |
| **Grafana Cloud** Free | Traces and metrics | 10,000 series, 50 GB of traces a month, kept 14 days | 2,401 series (24%), 0.14 GB | |
| **GitHub** | Code, checks, deploys | Free for a public repository | | A private one has a monthly limit of minutes |
| **Google Analytics** | Counts visits to the landing page only | Free | | |
| **DuckDNS, Let's Encrypt** | The server's name and certificate | Free | | |
| **Gen.xyz** | The domain | Paid once a year | | |

Elasticsearch, Temporal, OPA and Caddy are open software that Kairos runs itself, so they have no bill of their own.

### Models

| Model | Used for | Served by | Price and limit |
|---|---|---|---|
| **Nemotron 3 Super 120B** | Answers, root-cause analysis, change drafts | Nebius Token Factory | **Paid:** $0.30 per million tokens read, $0.90 per million written |
| Nemotron 3 Ultra 550B | The same, when Nebius is down or has no key | NVIDIA NIM | Free trial |
| Nemotron 3 Nano Omni 30B | Finding names, tags and values in documents | NVIDIA NIM | Free trial |
| Nemotron OCR v2 | Reading scans | NVIDIA NIM | Free trial |
| Nemotron 3.5 Super VL 120B | Reading engineering drawings | NVIDIA NIM | Free trial |
| Jina embeddings v3 | Turning text into vectors | Jina AI | 10 million tokens free per key, then $0.05 per million. 100 requests a minute on a free key |
| Whisper large v3 | Voice notes to text | Groq | $0.111 an hour of audio on the paid plan. A free account has [its own limits](https://console.groq.com/settings/limits) |
| Llama 3.1 70B | Third choice for answers | OpenRouter | $0.72 per million tokens, read or written |
| Gemini 2.5 Flash-Lite | Fourth choice for answers | Google | Free tier, or $0.10 read and $0.40 written per million |

- **The cost of an answer.** 5,000 tokens read and 500 written is $0.002. This is an example, not a measurement: Kairos does not record token counts. The
  written part is capped at 4,096 tokens, so it never passes $0.004.
- **Demo visitors** share a limit of 120 model actions an hour, and one sign-in gets 40 of them. Signing in again starts a new 40, so only the shared limit stops a script.
- **NVIDIA's free access is a trial.** Its [terms](https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf) allow testing and evaluation, not production.
  A real plant needs an NVIDIA subscription, a paid provider or its own hardware.
- **To pay nothing for answers,** remove `NEBIUS_TOKEN_FACTORY_API_KEY`. No code changes.

The order in which models are tried is in `backend/api/services/model_providers.py`.

### Server size

AWS on-demand prices for Mumbai, a month of 730 hours.

| Item | t3a.medium (**live**) | t4g.large | c7i-flex.large |
|---|---|---|---|
| Account plan | Paid | Paid | Free |
| Processor, memory | 2 vCPU, 4 GiB | 2 vCPU (Arm), 8 GiB | 2 vCPU, 4 GiB |
| Instance | $17.96 | $32.70 | $61.90 |
| 30 GB gp3 disk | $2.74 | $2.74 | $2.74 |
| 1 public IPv4 | $3.65 | $3.65 | $3.65 |
| **A month (a day)** | **$24.35 ($0.80)** | **$39.09 ($1.29)** | **$68.29 ($2.28)** |

**Memory.** At rest the containers use 1.3 GiB and the whole machine 2.1 GiB of 3.7 GiB. Elasticsearch takes more than half of the containers' share.
With the API on the server too, the machine reached 2.4 GiB under load.

- A 2 GiB server does not fit, even without the small services.
- Elasticsearch must keep its 512 MB heap (`docker-compose.yml`); on its default it grows to fill the machine.
- Measure on the server, never on a laptop: Celery starts one process per processor, so a laptop shows far more.

**t3a.medium is burstable.** It sustains 20% of each processor and the stack averages about 4%. Its credit mode is `standard`,
so a long burst slows down instead of costing more. Watch `CPUCreditBalance` during a bulk load.

### Where to check again

| Figure | Where |
|---|---|
| AWS credit and spending | [Credits](https://console.aws.amazon.com/billing/home#/credits), [free allowances](https://console.aws.amazon.com/billing/home#/freetier) |
| AWS prices | [Lambda](https://aws.amazon.com/lambda/pricing/), [DSQL](https://aws.amazon.com/rds/aurora/dsql/pricing/), [Cognito](https://aws.amazon.com/cognito/pricing/), [KMS](https://aws.amazon.com/kms/pricing/), [CloudFront plans](https://aws.amazon.com/cloudfront/pricing/) |
| Stores | [Neo4j](https://neo4j.com/docs/aura/quotas-and-limits/), [Qdrant](https://qdrant.tech/documentation/cloud/create-cluster/), [Redis](https://redis.io/pricing/), [Grafana](https://grafana.com/pricing/) |
| Models | [Nebius](https://nebius.com/models/nvidia/nemotron-3-super-120b-a12b), [Groq](https://console.groq.com/docs/speech-to-text), [Jina](https://jina.ai/api-dashboard/pricing/), [Gemini](https://ai.google.dev/gemini-api/docs/pricing), [OpenRouter](https://openrouter.ai/meta-llama/llama-3.1-70b-instruct) |

---

## 3. Before you start

You need an AWS account, a GitHub account (DuckDNS signs in with it), Docker, and the AWS CLI.

- [Plan](https://console.aws.amazon.com/billing/home#/freetier): a Free-plan account can launch only a few types, of which
  `c7i-flex.large` is the smallest that fits. It cannot charge your card, and it closes when the credit or 6 months run out.
- [Credits and expiry dates](https://console.aws.amazon.com/billing/home#/credits).

**The demo login is public on purpose.** "Explore the live demo" on the login page signs in as `demo@kairos.local`, whose
password is built into the website. Its role may write only to the showcase plant (`docs/demo-data.md`). Never point the button at
another account: the real plant's data has no automatic backup.

---

## 4. Stop surprise charges

Do this before launching anything, in [AWS Budgets](https://console.aws.amazon.com/costmanagement/home#/budgets):
**Create budget → Customize (advanced) → Cost budget**, monthly, recurring, fixed, all AWS services.

| Name | Amount | Advanced options → Charge types → Credits | Email alerts |
|---|---|---|---|
| `credit-burn-50usd` | 50.00 | **Untick** (shows how fast the credit burns) | Actual 80%, Forecasted 100% |
| `real-charges-1usd` (Paid plan only) | 1.00 | Leave ticked (shows what you would pay) | Actual 50%, Actual 100% |

---

## 5. Get an HTTPS name with DuckDNS

Sign in at [duckdns.org](https://www.duckdns.org) with GitHub and add a sub domain (this project uses `kairos-deterium`). Step 6
gives it an address. A Cloudflare quick tunnel does not work here: it cannot carry the Copilot's answer stream.

---

## 6. Launch the EC2 instance

Open the [launch page for Mumbai](https://ap-south-1.console.aws.amazon.com/ec2/home?region=ap-south-1#LaunchInstances:).

| Field | Value |
|---|---|
| Name | `kairos-backend` |
| AMI | Ubuntu Server 24.04 LTS, 64-bit (x86); 64-bit (Arm) for `t4g.large` |
| Instance type | `t3a.medium` (Paid plan) or `c7i-flex.large` (Free plan) |
| Key pair | Create `kairos-aws`, type ED25519, format `.pem` |
| Public IP | Enable |
| Security group | HTTP 80 and HTTPS 443 from `0.0.0.0/0`, SSH 22 from **My IP** until §17 is set up. Nothing else, ever |
| Storage | 30 GiB, gp3 |
| Advanced details | Credit specification **Standard**, metadata version **V2 only**, metadata hop limit **2** (with 1, a container cannot reach the role it signs in to DSQL with) |

The wizard may name the security group `launch-wizard-1` whatever you type.

1. [Allocate an Elastic IP](https://ap-south-1.console.aws.amazon.com/ec2/home?region=ap-south-1#Addresses:) and associate it with the instance.
2. On DuckDNS, paste it into **current ip** and click **update ip**. `dig +short kairos-deterium.duckdns.org` must then print it.
3. Store the key: `mv ~/Downloads/kairos-aws.pem ~/.ssh/ && chmod 400 ~/.ssh/kairos-aws.pem`.

---

## 7. Prepare the server

`ssh -i ~/.ssh/kairos-aws.pem ubuntu@kairos-deterium.duckdns.org`, then:

```bash
sudo apt-get update && sudo apt-get -y upgrade
sudo apt-get install -y make
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu

# 2 GiB of swap as a safety net
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

# Elasticsearch needs more memory maps than Ubuntu allows, and should stay out of swap
printf 'vm.max_map_count=262144\nvm.swappiness=10\n' | sudo tee /etc/sysctl.d/99-kairos.conf
sudo sysctl --system

exit   # log in again so the docker group applies
```

---

## 8. Copy the code

On your machine. It copies everything the server needs and never a `.env` file:

```bash
tools/deploy_backend.sh --files
```

For a server other than the live one, set `KAIROS_SERVER=ubuntu@<address>` first. `tools/_deploy_common.sh` holds the
addresses and the list of what is left out.

---

## 9. Production settings

AWS Parameter Store holds the live settings, and the server's `.env` is written from it. A change made by hand in the server's
`.env` is lost at the next deploy.

```bash
printf %s "$value" | tools/settings.sh set NAME   # store one
tools/settings.sh diff                            # names that differ from the server's .env
tools/settings.sh server                          # write the server's .env; the old one stays as .env.bak
```

On a new server run `touch ~/kairos/.env` once before `tools/settings.sh server`. `tools/settings.sh import` goes the other way and
stores every line of the server's `.env`.

These must differ from a development `.env`. Make each random value with `openssl rand -hex 32`.

| Setting | Value | Why |
|---|---|---|
| `APP_ENV` | `production` | Only `development` turns on the development shortcuts (a user without a login, no rate limit, default keys). Any other value counts as production, and the API then refuses to start without the secrets below |
| `APP_DEBUG` | `false` | The API refuses to start otherwise |
| `APP_SECRET_KEY` | random | Same |
| `INTERNAL_API_KEY` | random | The default value gives admin rights |
| `CONNECTOR_SHARED_SECRET` | random | The connector answers nothing but `/health` without it, and refuses to start on the default |
| `MOC_WEBHOOK_SECRET` | random | Signs the plant's change-approval calls (`API.md`, `POST /governance/moc/webhook`) |
| `DSQL_ENDPOINT` | the cluster's address | Where the tables are ([DATABASE.md](./DATABASE.md#aurora-dsql)). The API refuses to start without it |
| `S3_VAULT_HOST` | the bucket's address | Where the files are ([DATABASE.md](./DATABASE.md#files-on-s3)). Same |
| `COGNITO_USER_POOL_ID`, `COGNITO_CLIENT_ID` | the pool's id and its client's, printed by `tools/user_pool.sh` | Who may sign in ([DATABASE.md](./DATABASE.md#sign-in-on-cognito)). Same |
| `CORS_ORIGINS` | `["https://kairos.deterium.xyz","https://kairos.amplify.app"]` | Every address the website is served from |
| `RATE_LIMIT_PER_MINUTE` | `600` | Per address, the default. The website's own page renders come from a few shared addresses, so do not set it lower |
| `KAIROS_DOMAIN` | `kairos-deterium.duckdns.org` | Caddy's certificate |

---

## 10. Start the backend

On the server. **A new server first restores the search index**, or asset search and exact matches return nothing:

```bash
cd ~/kairos
docker volume create --label com.docker.compose.project=kairos --label com.docker.compose.volume=kairos-elasticsearch_data kairos_kairos-elasticsearch_data
docker run --rm -v kairos_kairos-elasticsearch_data:/data -v "$PWD/db/snapshots":/backup alpine sh -c "rm -rf /data/* && tar xzf /backup/kairos-es-data.tar.gz -C /data && chown -R 1000:0 /data"
```

On a running server, stop `kairos-elasticsearch` before the second command. Then build and start everything:

```bash
cd ~/kairos && make prod
```

It leaves out the API, OPA and the connector, which run on Lambda (§18). Always use `make prod`. A bare `docker compose up` also tries to build the website, which is not there.

---

## 11. Verify

```bash
curl -s "$(bash -c '. tools/_deploy_common.sh; echo $API_URL')/health/"
```

It answers JSON. `/health`, `/docs` and `/openapi.json` are public; `/health/detailed` needs a login. On the server,
`docker compose -f docker-compose.yml --profile prod ps` should show every service running and none unhealthy.

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://es.kairos-deterium.duckdns.org/
```

`401`: the certificate is valid and the search index is locked. The bare `kairos-deterium.duckdns.org` answers 502, because the API is not on the server.

---

## 12. The website on Amplify

The website is on the free Basic plan of the new AWS Amplify ([limits](#aws)). `make deploy-frontend` builds it in
Docker and uploads the finished files; a push to `main` runs the same script. `tools/deploy_frontend.sh --preview` sends the same build
to a separate preview address first.

**The `aws amplifygen3` commands below** are missing from older AWS CLIs, which answer "Found invalid choice". Update the CLI, or use the image named in
`tools/deploy_frontend.sh`, as the script does.

**Settings** are fixed at build time, and the script supplies them: the API's address from `tools/_deploy_common.sh`, and the files' address, the demo
login and the Google Analytics id from Parameter Store. Change one with `printf %s "$value" | tools/settings.sh set NAME website`, then deploy. The API holds the demo login too
([DATABASE.md](./DATABASE.md#sign-in-on-cognito)), so after changing that one run `make deploy-backend` as well. The website's address
must also be in `CORS_ORIGINS` (§9) and in the bucket's list (`tools/vault_bucket.sh`), or the browser's calls fail while `/health/` still answers.

**Visits** to the landing page are counted by Google Analytics when the setting `NEXT_PUBLIC_GA_ID` holds the property's id (`G-...`); blank turns
it off. The numbers are at [analytics.google.com](https://analytics.google.com). There is no cookie notice, because Google is told to set no cookie for
visitors in the EEA, the UK and Switzerland (`src/app/_landing/analytics.tsx`); expect those visits to be missing from the visitor numbers. The security
headers let Google in on `/` alone, never on a page where someone is signed in.

**What [`amplify-fixes.mjs`](../frontend/amplify-fixes.mjs) repairs.** AWS's Next.js adapter 1.1.0 has two open faults. The script stops the build when the
adapter's output no longer looks as expected, which is the moment to check whether they are fixed.

| Fault | Effect without the fix |
|---|---|
| [#133](https://github.com/aws-amplifygen3/amplifygen3/issues/133): a ready-made page answers a page-data request with HTML | A click to it reloads the whole site |
| [#136](https://github.com/aws-amplifygen3/amplifygen3/issues/136): nothing is compressed | A first visit is two to three times heavier |

**From nothing:** create the app `kairos` with a first `aws amplifygen3 deploy`, then
`aws amplifygen3 domain add kairos.deterium.xyz --app kairos --env production --dns-type manual`. It prints three records for the registrar.
Add the two that prove ownership, wait until `domain get` shows the certificate as issued, and only then point `kairos` at Amplify.
If the name already points at another host by `CNAME`, the certificate is refused when that host's `CAA` record does not list Amazon. Use an `A` record to the
old host until the certificate is issued.

**Way back** from a bad release: `aws amplifygen3 rollback`, or revert the commit and push.

---

## 13. Never run on the server

The server is connected to the stores that hold the golden dataset, which has no automatic backup. These write to them:

- `make seed`, `make load-dataset`, `make init-all`, `make purge-test-data`, `make nuke`
- the write scripts in `backend/scripts/`
- the full `pytest tests/` suite

---

## 14. Operate

**Roll back:** the steps are in the header of `tools/deploy_backend.sh`.

**When something breaks, AWS emails you.** [`tools/alarms.sh`](../tools/alarms.sh) sets four alarms, each checked every 5 minutes, and a second email says when it is over:

| Alarm | Means |
|---|---|
| `kairos-api-crashes` | The API crashed 3 times, or cannot start |
| `kairos-api-errors` | Visitors got 5 server errors |
| `kairos-connector-errors` | The connector failed once |
| `kairos-server-down` | The server failed its checks for 10 minutes, or is switched off |

They do not see one container that stops while the server runs: `make sync-check` does. To change the address, run `tools/alarms.sh EMAIL SERVER_INSTANCE_ID` with the new one, click the
link AWS sends, and remove the old one under SNS → Subscriptions.

**Stop for a while:** EC2 → Instances → `kairos-backend` → Instance state → Stop. The disk and the address still cost $0.21 a day.
Nothing is lost. The website stays up, but search loses exact matches, and documents, voice notes and briefs wait until it is back.

**Start again:** Instance state → Start, then wait two minutes. Every container starts by itself. After a long pause also check the AWS credit,
that Qdrant is not paused, and that `.github/workflows/uptime.yml` and `deps-audit.yml` are enabled. The first queries Neo4j daily, which otherwise
pauses after 3 idle days, and GitHub turns scheduled workflows off after 60 days without activity.

**Restart after updates.** Security updates install themselves but a new kernel needs a restart, about 2 minutes of downtime:

```bash
ssh kairos-ssm 'cat /var/run/reboot-required.pkgs 2>/dev/null | sort -u'
```

```bash
ssh kairos-ssm 'sudo reboot'
```

**Remove everything:** terminate the instance, release the Elastic IP, then look for leftovers in
[volumes](https://ap-south-1.console.aws.amazon.com/ec2/home?region=ap-south-1#Volumes:) and the
[global view](https://console.aws.amazon.com/ec2globalview/home).

### 14b. Staying in sync

| Command | What it does |
|---|---|
| `make sync-check` | Changes nothing. Compares this tree with GitHub, the server, Lambda, the website and the local containers, and the server's settings with Parameter Store. `tools/sync_check.sh --deep` also signs in as the demo user |
| `make deploy-backend` | Builds the Lambda packages, backs up the server, copies the code, writes the settings, runs `make prod`, restarts OPA and Caddy, updates Lambda, checks the result, and keeps the newest 3 backups |
| `make deploy-frontend` | Builds the website from this tree and publishes it on Amplify |
| `make local-refresh` | Rebuilds the local images and restarts the local containers |

Differences that are intended: the API address, `APP_ENV`, `CORS_ORIGINS`, the secrets, and the website's mode (`next dev` locally).

---

## 15. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| The API stops at start with a settings error | A setting in §9 is missing or still a default. The message names it |
| `kairos-backend-go` stops with "refusing to start" | `CONNECTOR_SHARED_SECRET` (or `INTERNAL_API_KEY`) is unset or still the default |
| Every user is `field_worker` and gets 403 | The accounts have no role. Set `custom:role` in the user pool ([DATABASE.md](./DATABASE.md#sign-in-on-cognito)) |
| The API cannot reach Elasticsearch or Temporal | Ports 80 or 443 are closed, or DuckDNS has the wrong address. Certificate errors are in `docker logs kairos-caddy` |
| CORS error in the browser | The website's address is missing from `CORS_ORIGINS`, or the API was not restarted after the change |
| The Copilot says "Failed to fetch" | A redirect went to `http://`. `curl -sI ".../search?q=x"` must show an `https://` location; the flag that does it is `--forwarded-allow-ips` in `backend/Dockerfile` |
| Asset search and exact matches are empty | The search index was not restored (§10) |
| Elasticsearch restarts | Check `free -h` and `dmesg \| tail`, that swap is on, and that `vm.max_map_count` is 262144 |
| Copilot answers arrive all at once | Something buffers the stream. Keep the Caddyfile without an `encode` block |
| Many 429 answers during a demo | Raise `RATE_LIMIT_PER_MINUTE` |
| SSH times out | Port 22 is closed. Use `ssh kairos-ssm`; if that fails, run `aws sts get-caller-identity --profile kairos-deploy` and check the server is Online in Systems Manager → Fleet Manager |

---

## 16. Deploy on push

A push to `main` starts `.github/workflows/deploy.yml`:

1. The tests, the linters and the website's build and package checks. If one fails, nothing is deployed.
2. It compares the code with what is live (`/kairos/deployed/` in Parameter Store) and runs `tools/deploy_backend.sh`, `tools/deploy_frontend.sh`,
   both or neither. An edit to one of the scripts that deploy a part counts as a change to it. They are the scripts `make deploy-backend` and `make deploy-frontend` run, so a deploy by hand gives the same result.

Each run shows under **Deployments → Production** on GitHub. A second push waits for the first deploy to finish. To deploy again without a commit, use
**Run workflow** on the Deploy workflow. To go back, revert the commit and push.

**Access.** GitHub stores no AWS key and no server key. Each run signs in with GitHub's own identity and gets the role `kairos-github-deploy` for an
hour. Only this repository's `Production` environment may ask for it, and only `main` may use that environment. The role can read the live settings,
update the Lambda functions and the website, and open a connection to the server, with a key that is made in the run and accepted for one minute.
It cannot change any role, or reach the tables, files or users through AWS. The server itself holds the live settings, and nobody
approves a run, so whoever can push to `main` can reach everything the server can. Give write access to this repository only to people you trust with
the live system, and have them use two-factor sign-in.

`tools/github_access.sh` creates all of this and can be run again. A deploy that adds a Lambda role or changes the policy of one stops on GitHub with
`AccessDenied`: run `tools/lambda_deploy.sh` by hand once. To take the access away, delete the role `kairos-github-deploy` in IAM.

---

## 17. SSH without an IP rule (Session Manager)

AWS carries the SSH connection, so port 22 stays closed and your address does not matter.

| Piece | What it is |
|---|---|
| Server role `kairos-ec2-ssm` | `AmazonSSMManagedInstanceCore`, so the server registers with Session Manager, and the policy `kairos-dsql` (`dsql:DbConnect` on the cluster), so the workers can open the database |
| IAM user `kairos-deploy`, policy `kairos-ssm-deploy` | May only open an SSH session to this one server |
| Its access key | `aws configure --profile kairos-deploy`, region `ap-south-1`. Never in `.env` or git |
| Plugin | `brew install --cask session-manager-plugin` |
| Your SSH key | `~/.ssh/kairos-aws.pem`; the tunnel replaces only the network path |

In `~/.ssh/config`:

```
Host kairos-ssm
  HostName i-012800d81f549557b
  User ubuntu
  IdentityFile ~/.ssh/kairos-aws.pem
  HostKeyAlias kairos-deterium.duckdns.org
  ProxyCommand aws ssm start-session --profile kairos-deploy --region ap-south-1 --target %h --document-name AWS-StartSSHSession --parameters portNumber=%p
```

The deploy scripts use this alias when it exists. To take access away, deactivate the key on `kairos-deploy` in IAM.

---

## 18. AWS Lambda

The API with OPA (`kairos-api`) and the Go connector (`kairos-connector`) run here, inside Lambda's free allowance ([§2](#aws)).
Elasticsearch, Temporal and Celery have to run all the time, so they stay on the server.

```
Browser ──► AWS Amplify (website)
   ├──────► Lambda kairos-api  [API + OPA]  ◄── kairos-wake, every 5 minutes
   │            ├─► Aurora DSQL, S3, Cognito, Neo4j Aura, Qdrant Cloud, Redis Cloud, model providers
   │            ├─► es.KAIROS_DOMAIN        password     ─┐
   │            └─► temporal.KAIROS_DOMAIN  certificate  ─┤
   └──────► S3 (files over 4 MB)                          ▼
            Lambda kairos-connector              EC2: Caddy ─► Elasticsearch, Temporal
                                                      Celery and Temporal workers ─► Redis Cloud, Aurora DSQL, S3
```

### Build and deploy

`make deploy-backend` runs both. On their own:

```bash
tools/lambda_package.sh   # build the zip files in dist/lambda/ and test them in Amazon's own Lambda image
tools/lambda_deploy.sh    # create or update the functions, their roles, logs and the wake-up schedule
```

| | `kairos-api` | `kairos-connector` |
|---|---|---|
| Runtime | `python3.12`, Arm | `provided.al2023`, Arm |
| Memory, timeout | 1,769 MB (one processor), 100 s | 256 MB, 30 s |
| Copies at most | 30 | 5 |
| Address | Streams, for the Copilot | Plain |
| AWS role | `kairos-lambda`: the tables, the files, sign-in and its log | `kairos-connector`: its log only |
| Own settings | [`infra/lambda/api.env`](../infra/lambda/api.env) | [`infra/lambda/connector.env`](../infra/lambda/connector.env) |

- Settings come from Parameter Store. `/kairos/server/NAME` is a line of the server's `.env`; `/kairos/lambda/NAME` replaces it for Lambda.
- Two limits are close: the unzipped API is 231 MB of 262 MB, and its settings use 3.9 KB of 4 KB. The scripts refuse a package over the limit and leave out settings that only repeat a default.
- A deploy sends the settings and libraries first and the code second. For the few seconds between, the old code runs with the new settings, which it ignores if it does not know them.
- Each deploy keeps the newest three versions of every library package and deletes the older ones.
- The PDF library does not fit, so the worker counts a drawing's pages instead of the upload, and a form's fields are read from its lines of text, not from its tables.
- The API reports to Grafana as `kairos-api-lambda`. Sleeping copies send their traces when they next wake, so Grafana counts late.

### What Lambda does differently

A copy answers one request at a time, is frozen between requests, and can disappear at any moment. Each line is a fault that was
measured, then fixed. Take one away and the fault returns.

| Fault | Fix | Where |
|---|---|---|
| A new copy takes 4 to 6 s | `kairos-wake` calls ten copies every 5 minutes, and the website waits 8 s for a read | `infra/lambda/wake.py`, `frontend/src/lib/api.ts` |
| Ten copies refused 12 of 60 requests | At most 30 copies | `tools/lambda_deploy.sh` |
| After a sleep the stores had closed their connections: a 500 | New connections after a sleep of 30 s or more, no background Neo4j loop | `backend/api/middleware/wake.py` |
| An unhandled error closed the connection and failed the next visitor's request | It becomes a 500 inside the app | `backend/api/middleware/errors.py` |
| Sleeping copies held all 30 Redis connections | Each is closed after use; Celery keeps no pool or results there | `backend/api/dependencies.py`, `backend/workers/celery_app.py`, `infra/lambda/run.sh` |
| Request counters would pass Grafana's free 10,000 series | One id per copy, and the dashboards count traces | `backend/api/middleware/telemetry.py`, `infra/grafana/` |
| No Caddy in front to add the security headers | The API sends them | `infra/lambda/run.sh` |
| A caller can fake `X-Forwarded-For` and dodge the rate limit | The address AWS recorded | `backend/api/middleware/ratelimit.py` |
| A request could arrive before OPA was up | The port opens once OPA answers | `backend/api/main.py` |
| Work started after a reply never finishes | The showcase date shift runs on Celery's schedule | `backend/workers/showcase_redate.py` |
| Lambda refuses a request over 6 MB | Files over 4 MB go straight from the browser to storage | `backend/api/services/uploads.py` |

### Elasticsearch and Temporal from outside

Neither has a lock of its own, so Caddy is the lock ([`infra/caddy/stores`](../infra/caddy/stores/stores.caddy)), on port 443 under two more names.

| Address | Who gets in | What they can do |
|---|---|---|
| `es.KAIROS_DOMAIN` | A 256-bit password, else 401 | Version check, search, and save or update one record in Kairos's own indices (real, `_demo` and `_public`). No index can be created or deleted |
| `temporal.KAIROS_DOMAIN` | The holder of one certificate | The client API and the health call, not the admin APIs |

`tools/store_access.sh --yes` makes or replaces both keys, then `tools/lambda_deploy.sh` gives Lambda its half. `--off` closes both addresses.

### First time, and going back

After the first `tools/lambda_deploy.sh`:

1. `tools/lambda_deploy.sh --open` lets anyone call both functions and prints their addresses. The API checks sign-in itself, the connector its shared secret.
2. Put the API's address in `API_URL` in `tools/_deploy_common.sh`, then run `make deploy-backend` and `make deploy-frontend`, which builds it into the website.
3. Import both files in `infra/grafana/dashboards-import/`.
4. Check `make sync-check`, the connector status page, a demo login and one Copilot answer.

Loading a dataset or starting with empty Elasticsearch indices needs the API on the server for a while: `make prod-api` there, then `make prod-api-stop`.

**To run the API on the server again:**

1. Name the three services in `PROD_API` (the Makefile says which), put `https://kairos-deterium.duckdns.org` in `API_URL`, and run `make deploy-backend`.
2. `make deploy-frontend`.
3. `tools/lambda_deploy.sh --close`.

### Risks

- **A flood costs money.** 30 busy copies cost about $60 a day. To stop the API at once:

  ```bash
  aws lambda put-function-concurrency --function-name kairos-api --reserved-concurrent-executions 0 --region ap-south-1
  ```

- **A restart of Redis Cloud** loses queued jobs and counters, because its free plan keeps nothing on disk.
- **Elasticsearch and Temporal are still on the server.** If it stops, search loses exact matches and documents are not processed.
