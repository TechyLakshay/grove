# Deploying Grove on AWS EC2

This guide puts Grove on one AWS server so it runs 24/7, even with your laptop off. You do it
once by hand, so you learn every piece; after that, updates are one command.

```
 Your phone / laptop                      AWS EC2 server (Ubuntu, t3.small)
 ┌───────────────┐   Tailscale (private)   ┌─────────────────────────────────────────┐
 │ browser / app │ ──────────────────────▶ │ Docker Compose                          │
 └───────────────┘                         │   grove (web app + Telegram bot)        │
 ┌───────────────┐   Telegram (Grove       │   worker (schedules, morning brief)     │
 │   Telegram    │ ◀── polls, no open      │   postgres + pgvector · redis · browser │
 └───────────────┘     port needed)        │   migrate (runs once on every start)    │
                                           └─────────────────────────────────────────┘
 No port is open to the internet. SSH and the web app are reachable only through Tailscale.
```

Files used: `docker-compose.yml`, `deploy/setup-server.sh`, `deploy/update.sh`,
`deploy/billing-guard.yaml`.

---

## 0. Cost and the "never get a surprise bill" plan

**Pick the AWS Free plan when you sign up.** On the Free plan AWS never charges you: when the
credits run out or 6 months pass (whichever comes first) the account closes by itself.

| | |
|---|---|
| Credits | $100 at sign-up, up to $100 more for trying AWS activities |
| Free plan length | 6 months or until credits are used up (check the date in **Billing → Credits**) |
| Charges on the Free plan | None. It must be upgraded to Paid before you can be billed |
| When it ends | Account closes; AWS keeps your data **90 days**, then deletes it unless you upgrade |
| AWS warns you | Emails at 50%, 25%, 10% credits left, and 15/7/2 days before the end |

**Grove's monthly cost** (approximate, Mumbai region; check the
[AWS Pricing Calculator](https://calculator.aws/) for your region):

| Item | Per month |
|---|---|
| t3.small server (2 vCPU, 2 GB RAM + 4 GB swap), 24/7 | ~$16 |
| 30 GB gp3 disk | ~$3 |
| Public IPv4 address | ~$3.6 |
| **Total** | **~$23** → $100 lasts about **4 months** |

Why t3.small: it is on the Free plan's allowed list (t3.micro, t3.small, t4g.small,
c7i-flex.large, m7i-flex.large…), and it is the cheapest one with enough memory once swap is
added. If Grove feels slow when the browser tool runs, stop the server and change the type to
`c7i-flex.large` (4 GB), but that costs ~3× more.

**The three safety nets:**
1. Free plan: no bill is possible.
2. If you ever upgrade to Paid: deploy `deploy/billing-guard.yaml` (step 10). It emails you at
   50% and 80% of your limit and **stops the server automatically** at 100%.
3. Backups leave AWS every week (step 11), so the account closing never loses your data.

---

## 1. Create the AWS account (15 minutes)

1. Sign up at aws.amazon.com and choose the **Free plan**.
2. **Secure the root user:** account menu → **Security credentials** → assign an **MFA device**
   (an authenticator app on your phone).
3. Region (top right): pick the one closest to you, e.g. **Asia Pacific (Mumbai) ap-south-1**.
   Everything below happens in this region.

Interview point: the root user can do anything, including closing the account. Protect it with
MFA and use it as little as possible.

## 2. Launch the server (10 minutes)

EC2 console → **Launch instance**:

| Setting | Value |
|---|---|
| Name | `grove` |
| Image (AMI) | **Ubuntu Server 24.04 LTS**, 64-bit (x86) |
| Instance type | **t3.small** |
| Key pair | **Create new key pair** → name `grove-key`, type ED25519, format `.pem`. It downloads once; keep it safe |
| Network → Firewall (security group) | Create one called `grove-sg`. Allow **SSH** from **My IP** only. Untick HTTP and HTTPS |
| Storage | **30 GiB, gp3** |

Click **Launch**, open the instance, and copy its **Public IPv4 address** and **Instance ID**.

Interview point: the security group is a firewall in front of the server. Only port 22, only
from your IP, and only until Tailscale works (step 5 removes even that).

## 3. Connect from your laptop (PowerShell)

Move the key somewhere safe and make it readable only by you (SSH refuses keys others can read):

```powershell
New-Item -ItemType Directory -Force $HOME\.ssh
```

```powershell
Move-Item $HOME\Downloads\grove-key.pem $HOME\.ssh\grove-key.pem
```

```powershell
icacls $HOME\.ssh\grove-key.pem /inheritance:r /grant:r "$($env:USERNAME):R"
```

Connect (replace the address):

```powershell
ssh -i $HOME\.ssh\grove-key.pem ubuntu@<PUBLIC-IP>
```

Type `yes` the first time. You are now on the server; the prompt looks like `ubuntu@ip-...:~$`.

## 4. Get the code and prepare the server

On the server. The repository is private, so give the server a **read-only deploy key**:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/github_grove -N "" -C "grove-server"
cat ~/.ssh/github_grove.pub
```

Copy the printed line into GitHub → the grove repository → **Settings → Deploy keys → Add
deploy key** (leave "Allow write access" off). Then:

```bash
cat >> ~/.ssh/config <<'EOF'
Host github.com
  IdentityFile ~/.ssh/github_grove
EOF
git clone git@github.com:TechyLakshay/grove.git ~/grove
cd ~/grove
sudo bash deploy/setup-server.sh
```

The script installs security updates (and turns on automatic ones), adds 4 GB of swap, installs
Docker and Tailscale, and adds a nightly backup job. Then:

```bash
sudo tailscale up --ssh
```

Open the link it prints and sign in with **the same Tailscale account as your phone and
laptop**. Then log out (`exit`) and back in, so `docker` works without `sudo`.

Interview point: a deploy key can read only this one repository, and nothing else in your
GitHub account. If the server is ever compromised, you delete that key.

## 5. Close the last open port

Find the server's Tailscale name on your laptop (`tailscale status`; it shows up as e.g.
`ip-172-31-5-9`). Check that SSH through Tailscale works:

```powershell
ssh ubuntu@<TAILSCALE-NAME>
```

It works without the `.pem` key (`--ssh` lets Tailscale handle the login; it may open a
browser page asking you to confirm, which is normal). Now, in the EC2
console → **Security groups → grove-sg → Edit inbound rules → delete the SSH rule → Save**.

The server now has **zero open ports**. Outgoing traffic (Groq, Telegram, Google) still works.

## 6. Copy your secrets and data (from your laptop)

**Stop Grove on your laptop first.** Two Groves polling one Telegram bot fight over messages.

From the project folder on your laptop (PowerShell), copy `.env` and `grove_data/`
(your `user.md`, lessons, and the encrypted Google login):

```powershell
scp .env ubuntu@<TAILSCALE-NAME>:~/grove/.env
```

```powershell
scp -r grove_data ubuntu@<TAILSCALE-NAME>:~/grove/
```

**Optional: bring your chats and memories along.** Make a fresh backup on the laptop
(`docker compose run --rm backup`), then copy the newest `.dump` file:

```powershell
scp backups\grove-<DATE>.dump ubuntu@<TAILSCALE-NAME>:~/grove/backups/
```

Never put `.env` in git, an image, or a chat. Interview point: secrets reach the server by hand
over an encrypted channel; the next step up is AWS Secrets Manager.

## 7. Server settings

On the server: `nano ~/grove/.env` and change these lines:

```
APP_ENV=production
COMPOSE_PROFILES=app
WEB_SECURE_COOKIES=true
WEB_ALLOWED_ORIGINS=https://<TAILSCALE-NAME>.<your-tailnet>.ts.net
```

(`<your-tailnet>` is shown in the Tailscale admin console under **DNS**.) Then lock the file:

```bash
chmod 600 ~/grove/.env
```

## 8. Start Grove

```bash
cd ~/grove
```

If you copied a `.dump` in step 6, restore it into the empty database first:

```bash
docker compose up -d postgres
docker compose exec -T postgres pg_restore -U grove -d grove --clean --if-exists --no-owner < backups/grove-<DATE>.dump
```

Start everything (the first build takes 5–15 minutes on a small server):

```bash
docker compose up -d --build
docker compose ps
curl -s http://127.0.0.1:8000/health
```

All services should say `running` / `healthy`, and `/health` should answer. `migrate` shows
`exited (0)`: that is correct, it runs once and stops.

## 9. Open it on your phone

On the server:

```bash
sudo tailscale serve --bg 8000
```

Open `https://<TAILSCALE-NAME>.<your-tailnet>.ts.net` on your phone or laptop (Tailscale on).
Send Grove a Telegram message too.

**Done check:** close your laptop. A reminder set for 5 minutes from now still arrives. Then
`sudo reboot` the server: Grove comes back by itself within a minute or two.

## 10. Billing guard (only if you upgrade to a Paid plan)

On the Free plan you can skip this: no bill is possible. On a Paid plan, do it on day one.

CloudFormation console → **Create stack → With new resources** → **Upload a template file** →
`deploy/billing-guard.yaml` → fill in:

| Parameter | Value |
|---|---|
| AlertEmail | your email |
| InstanceId | the Instance ID from step 2 |
| MonthlyLimitUsd | e.g. `30` |
| StopAtPercent | `100` (stop when the limit is reached) |

Tick "I acknowledge that AWS CloudFormation might create IAM resources" → **Submit**.

What it creates: a monthly budget, emails at 50% and 80%, and a **budget action** that stops the
server at 100%. Good to know:
- It counts usage **before** credits, so it shows Grove's real cost.
- AWS updates billing data a few times a day, so the stop can come a few hours late.
- Stopping ends the server charge, but the disk (~$3/month) is still billed. To stop all
  charges, take a final backup and **terminate** the instance.

Interview point: this is infrastructure as code. The whole guard is one reviewed file you can
deploy again in any account.

## 11. Living with it

**Update Grove** after you merge to `main` (on the server):

```bash
cd ~/grove && bash deploy/update.sh
```

It backs up, pulls, rebuilds, restarts (migrations run by themselves), and waits for `/health`.

**Logs:**

```bash
docker compose logs -f --tail=100 grove worker
```

**Backups:** made every night at 03:00 UTC into `~/grove/backups` (14 days kept). Copy them
off the server **every week** (from your laptop):

```powershell
scp -r ubuntu@<TAILSCALE-NAME>:~/grove/backups .\server-backups
```

These copies are what save you when the Free plan ends and the account closes.

**Restore** a backup: stop Grove (`docker compose stop grove worker`), run the `pg_restore`
line from step 8 with the chosen dump, unpack the matching `grove_data-<DATE>.tar.gz` over
`~/grove/grove_data`, then `docker compose up -d`.

**Pause to save credits:** EC2 console → instance → **Stop** (only the disk is billed). **Start**
it again later; Grove starts by itself. The public IP changes, but Tailscale doesn't care.

**Before the Free plan ends** (put the date in your calendar, 2 weeks before):
1. Copy the newest backups to your laptop.
2. Decide: upgrade to Paid (~$23/month, then do step 10) or move to a cheaper VPS. The same
   `docker-compose.yml` runs anywhere Docker runs.

## 12. If something goes wrong

| Problem | Fix |
|---|---|
| `ssh: Permissions for 'grove-key.pem' are too open` | Run the `icacls` line in step 3 again |
| `permission denied ... docker.sock` | Log out and back in after `setup-server.sh` |
| Build stops with "killed" | Out of memory: check swap with `free -h`; run `setup-server.sh` again |
| A service keeps restarting | `docker compose logs --tail=100 <service>` |
| Telegram replies twice or not at all | Grove is still running on your laptop too. Stop it there |
| Web app login fails on the phone | `WEB_ALLOWED_ORIGINS` must match the exact Tailscale address, with `https://` |
| "Google login has expired" | Log in again on the laptop, copy `grove_data/connectors/google_token.enc` to the server |
| Can't reach the server at all | EC2 console → instance → **Connect → EC2 serial console** or re-add the SSH rule for My IP |

## 13. Automatic deploys (CD)

After this one-time setup, every push to `main` that passes CI updates the server by itself:

```
push to main → CI (lint + tests) passes → GitHub joins your Tailscale network
            → SSH to the server with a deploy-only key → deploy/update.sh
            → backup, git pull, rebuild, wait for /health → green tick (or a failure email)
```

No port opens on AWS: GitHub reaches the server through Tailscale. The deploy key can only run
`update.sh`; even if it leaked, nobody could get a shell with it.

**1. Make a deploy key** (laptop, PowerShell, in a folder outside the repo):

```powershell
ssh-keygen -t ed25519 -f grove-deploy -N '""' -C grove-github-deploy
```

This makes `grove-deploy` (private, goes to GitHub) and `grove-deploy.pub` (public, goes to the
server).

**2. Let the key run only the update** (server): open `~/.ssh/authorized_keys` with
`nano ~/.ssh/authorized_keys` and add **one** line at the end, with the whole text of
`grove-deploy.pub` after the options:

```
restrict,command="cd ~/grove && bash deploy/update.sh" ssh-ed25519 AAAA...your key... grove-github-deploy
```

`restrict` turns off everything else (terminal, port forwarding); `command=` runs the update
whatever GitHub asks for.

**3. Save the server's identity** (laptop, with Tailscale on):

```powershell
ssh-keyscan grove-aws
```

Copy the output lines; GitHub uses them to be sure it talks to your real server.

**4. Let GitHub join your Tailscale network** (Tailscale admin console):
- **Access controls**: add `"tagOwners": {"tag:ci": ["autogroup:admin"]},` inside the policy and
  save. (With the default "allow all" policy nothing else is needed; if you restricted access,
  also allow `tag:ci` to reach the server on port 22.)
- **Settings → OAuth clients → Generate**: scope **Auth Keys: write**, tag **tag:ci**. Copy the
  client ID and secret (the secret is shown once).

GitHub's runners appear as short-lived `tag:ci` machines and remove themselves after each run.

**5. Add the secrets to GitHub** (repo → Settings → Secrets and variables → Actions):

| Kind | Name | Value |
|---|---|---|
| Secret | `TS_OAUTH_CLIENT_ID` | from step 4 |
| Secret | `TS_OAUTH_SECRET` | from step 4 |
| Secret | `DEPLOY_SSH_KEY` | the whole `grove-deploy` file (private key) |
| Secret | `DEPLOY_KNOWN_HOSTS` | the lines from step 3 |
| Variable | `DEPLOY_HOST` | `grove-aws` (the server's Tailscale name) |
| Variable | `DEPLOY_USER` | `ec2-user` |

Then delete `grove-deploy` from the laptop: GitHub has it, and the server only trusts it for
updates.

**6. Try it**: repo → **Actions → Deploy → Run workflow**. Open the run to watch `update.sh`'s
output. From now on, merging to `main` deploys by itself.

**If a deploy fails:** the job turns red and GitHub emails you; the server keeps running what
it had if the build failed, and `update.sh` made a backup first. Read the step's output, or on
the server `docker compose logs --tail=100 grove worker`.

| Problem | Fix |
|---|---|
| `ping` step times out | Server off, or its Tailscale name isn't `grove-aws` (check `tailscale status`) |
| `Host key verification failed` | Redo step 3 and update `DEPLOY_KNOWN_HOSTS` |
| `Permission denied (publickey)` | The line in `authorized_keys` doesn't match `grove-deploy.pub`; or Tailscale SSH is on for the server (`tailscale set --ssh=false` there) |
| `git pull` fails | Files were edited on the server; undo with `git -C ~/grove status` / `git checkout -- <file>` |

## Interview cheat sheet

- **Why one VM + Docker Compose?** One user, one machine: simple, cheap, easy to reason about.
  The same compose file runs on a laptop, a VPS, or EC2.
- **What would you change at scale?** Managed Postgres (RDS) for automatic backups and
  failover, managed Redis (ElastiCache), containers on ECS or Kubernetes, images built in CI
  and pulled from a registry, secrets in Secrets Manager.
- **Security:** zero open ports (Tailscale), databases bound to localhost, read-only deploy key,
  root MFA, automatic security updates, secrets only in a `chmod 600` file.
- **Reliability:** `restart: unless-stopped`, health checks, a worker heartbeat with Telegram
  alerts, migrations that run before the app starts, nightly backups copied off the machine.
- **Cost control:** Free plan, a budget with an automatic stop action (CloudFormation), and
  knowing what a stopped instance still costs (its disk).
