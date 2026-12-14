# Deploying CodeLens to an Azure VM (staging)

This puts the whole CodeLens stack on **one Linux virtual machine** with free automatic
https, using the same Docker images that pass the smoke test. It is meant for a
**staging trial** on a test repository, not for production (see
[`PRODUCTION_HARDENING.md`](PRODUCTION_HARDENING.md)).

```
Internet ──https──▶ Caddy (ports 80/443, certificates)
                      └──▶ nginx (SPA + /api proxy) ──▶ FastAPI ──▶ PostgreSQL + pgvector
                                                          │      └─▶ Redis ◀── Celery worker
GitHub webhooks ──https──▶ same address, /api/v1/webhooks/github
```

Only Caddy is reachable from the internet. The database, Redis and the API are
reachable only inside Docker.

**Files involved:**
* `docker-compose.staging.yml`: adds Caddy and closes the other ports.
* `deploy/Caddyfile`
* `deploy/staging.env.example`: the `.env` template.
* `deploy/setup-server.sh`: one-time server preparation.
* `deploy/deploy.sh`: start or update the stack.

**Time:** about 45 minutes the first time, most of it waiting for the image build.

**Verified:** this guide was followed end to end in December 2026 on an Azure for Students
subscription (VM in *India South Central*, size B2als_v2). Sign-in, indexing, chat, the
dependency graph, push webhooks and pull request analysis all worked. The pitfalls hit on
the way are written into the steps below and the troubleshooting table.

---

## 0. Before you start

You need:
* An Azure subscription. **Azure for Students** gives credit without a credit card;
  sign up with your university email.
* The latest CodeLens code **pushed to GitHub**: the server downloads it from there.
* Your **GitHub App** details: App ID, slug, client ID, client secret, and the private
  key `.pem` file.
* A **webhook secret** you generated, e.g. with
  `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
* A **Gemini API key**.
* The App installed on your **test repository only** (*Only select repositories*).

### Choosing a region: two constraints

1. **Your subscription may allow only a few regions.** Azure for Students subscriptions
   carry a policy listing them; creating a VM elsewhere fails with
   `RequestDisallowedByAzure`. To see the list: portal → **Policy** → **Assignments** →
   *Allowed resource deployment regions* → **View parameters**. (Azure support can be
   asked to add a region.)
2. **The Gemini API must accept requests from the region.** Google decides by the
   server's IP address, and its view of some new Azure regions differs from what IP
   lookup sites show. Observed in December 2026:

   | Region | Gemini API | Notes |
   |---|---|---|
   | India South Central | ✅ Works | No B-series price listed yet; needs the MTU fix in step 5 |
   | Malaysia West | ❌ `User location is not supported for the API use.` | Even though Malaysia is on Google's list |
   | UAE North | Not tested | B2als_v2 was not offered to a student subscription |

   Always run the Gemini check in **step 4b** right after creating the VM, before
   spending time on the rest. If it fails, delete the VM and try another region.

## 1. Create the virtual machine (Azure portal)

1. Go to <https://portal.azure.com> → **Create a resource** → **Virtual machine** → **Create**.
2. **Basics** tab:
   | Field | Value |
   |---|---|
   | Subscription | *Azure for Students* |
   | Resource group | **Create new** → `codelens-staging` |
   | Virtual machine name | `codelens-staging` |
   | Region | An allowed region where Gemini works (see *Choosing a region* above). The Region list shows "recommended" regions first; the rest are under **Other**. |
   | Availability options | *No infrastructure redundancy required* |
   | Security type | *Standard* (or *Trusted launch*; both work) |
   | Image | **Ubuntu Server 24.04 LTS - x64 Gen2**, architecture **x64** |
   | Size | **Standard_B2als_v2** (2 vCPU, 4 GiB), the cheapest 4 GiB size; Standard_B2s also works where offered. Use *See all sizes* and search. Avoid sizes with less than 4 GiB, and check that no red quota or availability error appears under the size. |
   | Azure Spot discount | Leave **unticked**: Spot VMs can be stopped by Azure at any time |
   | Authentication type | **SSH public key** |
   | Username | `azureuser` |
   | SSH public key source | *Generate new key pair* (RSA). The downloaded file is named after the key pair, e.g. `codelens-staging_key.pem` |
   | Public inbound ports | *Allow selected ports* → **SSH (22), HTTP (80), HTTPS (443)** (all three) |
3. **Disks** tab: OS disk type **Standard SSD** (the default may be Premium SSD, which
   costs more), size **32 GiB**. That was enough for staging; choose 64 GiB for more
   room. A disk can grow later but never shrink.
4. **Networking** tab: keep the new virtual network and the new **public IP**. Azure's
   standard public IP is static, so the address does not change when you stop the VM.
   Tick **Delete public IP and NIC when VM is deleted**.
5. **Management** tab: tick **Enable auto-shutdown** if offered. Choose a time (e.g.
   23:00), your time zone, and optionally your email for a warning. **Newer regions
   (Malaysia West, India South Central) do not offer auto-shutdown**: there you must
   stop the VM yourself (step 11).
6. **Review + create** → wait for *Validation passed* and check the hourly price →
   **Create** → **Download private key and create resource**. Keep the downloaded `.pem`
   file safe, outside any project folder; it is the only way to log in.

## 2. Give the VM a free DNS name

Let's Encrypt (https) needs a name, not a bare IP address. Azure provides one free:

1. Open the VM → **Overview** → next to **DNS name**, click **Not configured**
   (or open the VM's public IP resource → **Configuration**).
2. **DNS name label**: e.g. `codelens-staging` → **Apply** (or **Save**).
3. Your address is now `codelens-staging.<region>.cloudapp.azure.com`, shown on the
   Overview page. This is your **`<your-dns-name>`** in the rest of this guide.

## 3. Tighten SSH (recommended)

VM → **Networking** → **Network settings** → the inbound rule for **SSH (22)** → set
**Source** to **My IP address** → **Save**. Leave 80 and 443 open to everyone: Let's
Encrypt and GitHub webhooks must reach them.

## 4. Connect from Windows

In PowerShell, move the key out of Downloads and protect it once (Windows OpenSSH
refuses keys that other users can read), then connect. Use your key's actual file name:

```powershell
New-Item -ItemType Directory -Force "$HOME\.ssh"
```
```powershell
Move-Item "$HOME\Downloads\codelens-staging_key.pem" "$HOME\.ssh\codelens-staging_key.pem"
```
```powershell
icacls "$HOME\.ssh\codelens-staging_key.pem" /inheritance:r /grant:r "$($env:USERNAME):(R)"
```
```powershell
ssh -i "$HOME\.ssh\codelens-staging_key.pem" azureuser@<your-dns-name>
```

Answer `yes` to the fingerprint question the first time.

## 4b. Check that Gemini works from this server

Do this **before** anything else. On the server, paste your Gemini key when prompted
(it is not shown or saved):

```bash
read -rsp "Gemini API key: " K; echo
curl -s -o /dev/null -w "%{http_code}\n" -H "x-goog-api-key: $K" \
  "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1"
curl -s -H "x-goog-api-key: $K" \
  "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1" | grep -m1 '"message"'
unset K
```

* `200` (and no message): Gemini works here. Continue.
* `400` with `User location is not supported for the API use.`: Google blocks this
  region. Indexing and chat cannot work here. Delete the VM's resource group and create
  the VM in another allowed region.

## 5. Prepare the server (one time)

On the server:

```bash
git clone https://github.com/<owner>/CodeLens-AI.git
cd CodeLens-AI
bash deploy/setup-server.sh
exit
```

The script installs Docker (from Docker's official repository), adds 2 GB of swap and
turns on the firewall (SSH, HTTP and HTTPS only). Log out (`exit`) and SSH in again so
your user can run `docker` without `sudo`.

### 5b. Check the network packet size (MTU)

In **India South Central**, packets of the default size (MTU 1500) are silently dropped
on some routes. The server's own `curl` works, but newer TLS clients inside containers
send a larger first handshake message and hang. The image build then stalls at
`pip install` with endless `Retrying … SSLError(SSLEOFError…)` lines.

Test before building (should print `200 200 200`):

```bash
docker run --rm curlimages/curl:latest sh -c \
  'for i in 1 2 3; do curl -s -o /dev/null -m 15 -w "%{http_code} " https://pypi.org/simple/fastapi/ || printf "FAIL "; done; echo'
```

If you see `000 FAIL`, set the MTU to 1400 for the server and for Docker, permanently:

```bash
IF=$(ip -o -4 route show to default | awk '{print $5}' | head -1)
MAC=$(cat /sys/class/net/$IF/address)
sudo ip link set dev "$IF" mtu 1400
printf 'network:\n  version: 2\n  ethernets:\n    %s:\n      match:\n        macaddress: "%s"\n      mtu: 1400\n' "$IF" "$MAC" \
  | sudo tee /etc/netplan/90-mtu-1400.yaml >/dev/null
sudo chmod 600 /etc/netplan/90-mtu-1400.yaml && sudo netplan generate
echo '{"mtu": 1400, "default-network-opts": {"bridge": {"com.docker.network.driver.mtu": "1400"}}}' \
  | sudo tee /etc/docker/daemon.json >/dev/null
sudo systemctl restart docker
```

Run the test again; it should now print `200 200 200`. The setting survives VM restarts.

## 6. Copy the GitHub App private key

From **your Windows PowerShell** (not the server):

```powershell
scp -i "$HOME\.ssh\codelens-staging_key.pem" "C:\path\to\your-app.private-key.pem" azureuser@<your-dns-name>:~/github-app.pem
```

Then on the server:

```bash
cd ~/CodeLens-AI
mkdir -p secrets
mv ~/github-app.pem secrets/github-app.pem
```

`deploy.sh` gives the file to the containers' user (uid 10001) with mode 400.

## 7. Create the configuration

On the server:

```bash
cd ~/CodeLens-AI
cp deploy/staging.env.example .env
python3 -c "import secrets; print(secrets.token_hex(32))"   # run twice: SECRET_KEY and POSTGRES_PASSWORD
nano .env
```

Replace **every** `<...>`. In particular:
* `<your-dns-name>`, in **four** places: `SITE_ADDRESS` (bare name, no `https://`),
  `FRONTEND_URL`, `BACKEND_URL` and `BACKEND_CORS_ORIGINS`.
* `SECRET_KEY` and `POSTGRES_PASSWORD`: two **different** generated values.
* Gemini and GitHub values, and `GITHUB_WEBHOOK_SECRET` (the one you generated).

Save with `Ctrl+O`, `Enter`, then exit with `Ctrl+X`. Never commit `.env` or paste its
values anywhere public.

**Moving to another server later:** copy the finished `.env` (and the key) with `scp` to a
private folder on your own computer, outside any git repository. A new server then only
needs the address lines changed, and keeps the same `GITHUB_WEBHOOK_SECRET`, so the
GitHub App's secret does not change.

## 8. Start CodeLens

```bash
cd ~/CodeLens-AI
bash deploy/deploy.sh
```

The script:
1. checks `.env` (it stops if a `<placeholder>` is left);
2. fixes the key permissions;
3. builds the images (about 10–30 minutes the first time);
4. starts everything and waits until the API is ready.

Then open **`https://<your-dns-name>`** in your browser. The first https request may take
about 30 seconds while Caddy gets the certificate.

Check readiness: `https://<your-dns-name>/ready` should return
`{"ready":true,"checks":{"database":true,"redis":true}}`. The public health endpoints give only
that verdict. To check the worker, run on the server:

```bash
docker compose -f docker-compose.yml -f docker-compose.staging.yml exec celery_worker \
  celery -A app.workers.celery_app inspect ping
```

If the API stops with a configuration error, it lists exactly which settings are missing
or insecure:

```bash
docker compose -f docker-compose.yml -f docker-compose.staging.yml logs backend --tail 50
```

## 9. Point the GitHub App at the server

GitHub → **Settings** → **Developer settings** → **GitHub Apps** → your App → **Edit**:

1. **General** tab:
   * **Homepage URL**: `https://<your-dns-name>`.
   * **Callback URL** (GitHub now labels it **Redirect URI**): click **Add redirect
     URI** and add `https://<your-dns-name>/api/v1/auth/callback`. Keep your
     `localhost` one so local development still works. Leave *Allow wildcard matching*
     unticked.
   * **Request user authorization (OAuth) during installation**: leave **unchecked**.
   * **Setup URL** (under *Post installation*): `https://<your-dns-name>/api/v1/auth/github/login`.
     Only one is allowed; if it still points to `localhost`, changing repository access
     redirects to a dead page.
   * **Webhook**: tick **Active**.
     * **Webhook URL**: `https://<your-dns-name>/api/v1/webhooks/github`
     * **Webhook secret**: the same value as `GITHUB_WEBHOOK_SECRET` in `.env`. To
       display it on the server: `grep ^GITHUB_WEBHOOK_SECRET= ~/CodeLens-AI/.env | cut -d= -f2`.
       When you later only change the URL, leave the secret box empty: GitHub keeps the
       existing value.
   * **Save changes**. GitHub sends a `ping` webhook; the backend logs it as `200 OK`.
2. **Permissions & events** tab → **Subscribe to events**: tick **Push** and **Pull
   request** → **Save changes**. Repository permissions must stay **read-only**.
   (Installation events are sent automatically.)
3. **Advanced** tab → **Recent Deliveries** shows every webhook GitHub sent and the
   response. A green tick means CodeLens accepted it.

## 10. Staging checklist

| # | Do | Expect |
|---|---|---|
| 1 | Open `https://<your-dns-name>` | The dashboard loads with a padlock (valid https) |
| 2 | **Sign in with GitHub** | You are signed in; the URL contains no token |
| 3 | **Repositories** → connect the test repository | Indexing starts by itself and finishes `succeeded` |
| 4 | **Codebase Chat**: ask about the code | An answer with citations that open the right lines |
| 5 | **Dependency Analysis** | The graph renders, with no errors in the browser console |
| 6 | Push a small commit to the test repository | GitHub → *Recent Deliveries* shows `push` accepted; an incremental index runs |
| 7 | Open a pull request in the test repository | `pull_request` delivery accepted; the analysis appears under **Pull Requests**; **nothing is posted on GitHub** |
| 8 | **Log out**, then try the old session (e.g. browser back) | You are signed out; the old session is rejected |

Close the test PR without merging when you are done.

Notes from the verified run:
* Row 6: a commit that touches only non-code files (e.g. `README.md`) still moves the
  index to the new commit, with *0 files changed*. Edit a source file to see files
  re-embedded.
* Row 3 can pause with **Retrying at …** on the free Gemini tier. See *Gemini free-tier
  limits* below; the finished embeddings are kept, so the retry only does the rest.

### Gemini free-tier limits

The free tier allowed **1,000 embedded texts per day per model** (quota
`EmbedContentRequestsPerDayPerProjectPerModel-FreeTier`, December 2026). Each code chunk
counts as one, even inside a batch, and every use of the same key counts: your laptop and
the server share it. A ~30-file repository needs ~750. There is also a per-minute limit,
so CodeLens waits about a minute between batches of 100.

When the quota is used up, CodeLens parks the job and retries every hour; the
**Index** button stays disabled while a job waits. The daily quota resets at midnight US
Pacific time (13:30 IST). After that, the next retry or an **Index** click finishes the job.
Larger repositories need several days on the free tier, or billing enabled on the Google
AI project.

## 11. Costs: keep it within the free credit

* **Stop** the VM in the portal (**Overview → Stop**) when you are not testing. The
  status must read **Stopped (deallocated)**: shutting down from inside the VM still
  bills for compute. A stopped VM costs only its disk and IP (a few cents a day).
* Auto-shutdown (step 1) is a safety net where the region offers it; otherwise stopping
  is up to you. Starting again is **Overview → Start**. The containers come back on
  their own (`restart: always`).
* Prices differ a lot by region: B2als_v2 cost about $18/month (24/7) in Central India
  but about $31 in Malaysia West, and new regions may show *Price unavailable*. Check
  actual charges in **Cost Management** after a day.
* While the VM is stopped, the site is offline and GitHub webhooks fail. GitHub shows
  them in *Recent Deliveries*, where you can **Redeliver** them, or click **Index** in
  CodeLens after starting.
* Check the remaining credit in the Azure portal under **Education** or **Cost
  Management**. With Azure for Students, services stop instead of charging you when
  the credit runs out.
* To remove everything: delete the **`codelens-staging`** resource group. This deletes
  the VM, disk, IP and all data permanently.

## 12. Day-to-day operations

```bash
cd ~/CodeLens-AI
# Update to the latest pushed code
git pull && bash deploy/deploy.sh

# Logs
docker compose -f docker-compose.yml -f docker-compose.staging.yml logs -f backend celery_worker

# Status
docker compose -f docker-compose.yml -f docker-compose.staging.yml ps

# Database backup (to a file in the current directory)
docker compose -f docker-compose.yml -f docker-compose.staging.yml exec -T db \
  pg_dump -U codelens codelens_ai | gzip > codelens-$(date +%F).sql.gz
```

Never run `docker compose ... down -v` on the server: `-v` deletes the database volume.

## 13. Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| Browser cannot connect at all | The VM is stopped, or ports 80/443 are not open in the VM's **Networking** rules |
| Certificate error, or `caddy` logs show ACME failures | The DNS label is not set or is misspelt in `SITE_ADDRESS`, or port 80 is blocked. Check with `... logs caddy` |
| `deploy.sh`: "API did not become ready" | Read the printed backend logs; in production mode the API lists every missing or insecure setting |
| "The GitHub App private key file exists but cannot be read" | Run `bash deploy/deploy.sh` again (it fixes the ownership), or `sudo chown 10001:10001 secrets/github-app.pem && sudo chmod 400 secrets/github-app.pem` |
| Sign-in returns to GitHub with a redirect error | The callback URL in the App settings does not match `https://<your-dns-name>/api/v1/auth/callback` exactly |
| Webhook deliveries fail with 401/403 | `GITHUB_WEBHOOK_SECRET` differs from the App's webhook secret. Fix it, run `deploy.sh`, then **Redeliver** |
| No webhook deliveries at all | **Push** and **Pull request** are not ticked under *Subscribe to events*, or the webhook is not *Active* |
| Containers restart or the VM is very slow during indexing | Out of memory. Make sure the size has 4 GiB (B2als_v2 or B2s) and swap is on (`swapon --show`) |
| VM creation fails with `RequestDisallowedByAzure` | The region is not allowed for your subscription. Check the allowed list (see *Choosing a region*) |
| All sizes listed under *Size not available* | No quota or capacity for that region in your subscription. Try another allowed region |
| Indexing fails: `User location is not supported for the API use.` | Google blocks Gemini from this server's region. Move to another region (step 4b check) |
| `deploy.sh` stalls on `pip install` with `SSLEOFError` retries | MTU problem on the region's network. Apply step 5b, then run `deploy.sh` again |
| Repository shows **Retrying at …**, worker logs `HTTP 429` / `exceeded your current quota` | Gemini free-tier quota. Per-minute: it continues on its own. Daily: wait for the reset (see *Gemini free-tier limits*) |
| Signed out after an upgrade | Expected once after migration 009 (sessions moved server-side) |
