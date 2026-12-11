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

## 1. Create the virtual machine (Azure portal)

1. Go to <https://portal.azure.com> → **Create a resource** → **Virtual machine** → **Create**.
2. **Basics** tab:
   | Field | Value |
   |---|---|
   | Subscription | *Azure for Students* |
   | Resource group | **Create new** → `codelens-staging` |
   | Virtual machine name | `codelens-staging` |
   | Region | One near you, e.g. *(Asia Pacific) Central India*. If Azure says the region is not allowed for your subscription, pick another. |
   | Availability options | *No infrastructure redundancy required* |
   | Security type | *Standard* |
   | Image | **Ubuntu Server 24.04 LTS - x64 Gen2** |
   | Size | **Standard_B2s** (2 vCPU, 4 GiB). Click *See all sizes* if it is not listed. Smaller sizes do not have enough memory. |
   | Authentication type | **SSH public key** |
   | Username | `azureuser` |
   | SSH public key source | *Generate new key pair*, key name `codelens-staging-key` |
   | Public inbound ports | *Allow selected ports* → **SSH (22), HTTP (80), HTTPS (443)** |
3. **Disks** tab: OS disk type **Standard SSD**. Set the size to **64 GiB**: Docker images
   and the database need more than the 30 GiB default.
4. **Networking** tab: keep the new virtual network and the new **public IP**. Azure's
   standard public IP is static, so the address does not change when you stop the VM.
5. **Management** tab: tick **Enable auto-shutdown**. Choose a time (e.g. 23:00), your
   time zone, and optionally your email for a warning before it shuts down.
6. **Review + create** → **Create** → **Download private key and create resource**.
   Keep the downloaded `codelens-staging-key.pem` safe; it is the only way to log in.

## 2. Give the VM a free DNS name

Let's Encrypt (https) needs a name, not a bare IP address. Azure provides one free:

1. Open the VM → **Overview** → next to **DNS name**, click **Not configured**
   (or open the VM's public IP resource → **Configuration**).
2. **DNS name label**: e.g. `codelens-staging` → **Save**.
3. Your address is now `codelens-staging.<region>.cloudapp.azure.com`, shown on the
   Overview page. This is your **`<your-dns-name>`** in the rest of this guide.

## 3. Tighten SSH (recommended)

VM → **Networking** → **Network settings** → the inbound rule for **SSH (22)** → set
**Source** to **My IP address** → **Save**. Leave 80 and 443 open to everyone: Let's
Encrypt and GitHub webhooks must reach them.

## 4. Connect from Windows

In PowerShell, protect the key file once (Windows OpenSSH refuses keys that other users
can read), then connect:

```powershell
icacls "$HOME\Downloads\codelens-staging-key.pem" /inheritance:r /grant:r "$($env:USERNAME):(R)"
```
```powershell
ssh -i "$HOME\Downloads\codelens-staging-key.pem" azureuser@<your-dns-name>
```

Answer `yes` to the fingerprint question the first time.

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

## 6. Copy the GitHub App private key

From **your Windows PowerShell** (not the server):

```powershell
scp -i "$HOME\Downloads\codelens-staging-key.pem" "C:\path\to\your-app.private-key.pem" azureuser@<your-dns-name>:~/github-app.pem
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

Save with `Ctrl+O`, `Enter`, then exit with `Ctrl+X`. Never copy `.env` anywhere else
or commit it.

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

Check readiness: `https://<your-dns-name>/ready?details=true` should show the database,
Redis and one worker as `ok`.

If the API stops with a configuration error, it lists exactly which settings are missing
or insecure:

```bash
docker compose -f docker-compose.yml -f docker-compose.staging.yml logs backend --tail 50
```

## 9. Point the GitHub App at the server

GitHub → **Settings** → **Developer settings** → **GitHub Apps** → your App → **Edit**:

1. **General** tab:
   * **Callback URL**: click **Add Callback URL** and add
     `https://<your-dns-name>/api/v1/auth/callback`. Keep your `localhost` one so local
     development still works.
   * **Request user authorization (OAuth) during installation**: leave **unchecked**.
   * **Webhook**: tick **Active**.
     * **Webhook URL**: `https://<your-dns-name>/api/v1/webhooks/github`
     * **Webhook secret**: the same value as `GITHUB_WEBHOOK_SECRET` in `.env`.
   * **Save changes**.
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

## 11. Costs: keep it within the free credit

* **Stop** the VM in the portal (**Overview → Stop**) when you are not testing. The
  status must read **Stopped (deallocated)**: shutting down from inside the VM still
  bills for compute. A stopped VM costs only its disk and IP (a few cents a day).
* Auto-shutdown (step 1) is a safety net; starting again is **Overview → Start**. The
  containers come back on their own (`restart: always`).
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
| Containers restart or the VM is very slow during indexing | Out of memory. Make sure the size is B2s (4 GiB) and swap is on (`swapon --show`) |
| Signed out after an upgrade | Expected once after migration 009 (sessions moved server-side) |
