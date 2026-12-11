#!/usr/bin/env bash
# Start or update the CodeLens staging stack on the server.
# Run from the repository root:   bash deploy/deploy.sh
#
# Checks the configuration first, then (re)builds and starts every container and
# waits until the API reports ready. Database data survives: volumes are never removed.
set -euo pipefail
cd "$(dirname "$0")/.."

COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.staging.yml)
fail() { echo "ERROR: $*" >&2; exit 1; }

echo "==> Checking configuration"
[ -f .env ] || fail ".env is missing. Run: cp deploy/staging.env.example .env  and fill it in."
if grep -nE '<[a-z-]+>' .env; then
  fail "The lines above in .env still contain <placeholders>."
fi
grep -q '^ENVIRONMENT=production' .env || fail "Set ENVIRONMENT=production in .env for staging."
site="$(grep -E '^SITE_ADDRESS=' .env | cut -d= -f2-)"
[ -n "$site" ] || fail "SITE_ADDRESS is empty in .env."
case "$site" in http*|*/*) fail "SITE_ADDRESS must be a bare host name, e.g. codelens.example.com (no https://, no path).";; esac

key="./secrets/github-app.pem"
[ -f "$key" ] || fail "GitHub App private key not found at $key (copy it there; see the guide)."
owner="$(stat -c %u "$key")"
mode="$(stat -c %a "$key")"
if [ "$owner" != "10001" ] || [ "$mode" != "400" ]; then
  echo "    Fixing private key ownership for the containers' user (uid 10001, mode 400)"
  sudo chown 10001:10001 "$key"
  sudo chmod 400 "$key"
fi

echo "==> Building and starting containers (the first build takes several minutes)"
"${COMPOSE[@]}" up -d --build --remove-orphans

echo "==> Waiting for the API to become ready"
for _ in $(seq 1 60); do
  if out="$("${COMPOSE[@]}" exec -T backend python -c \
      "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/ready', timeout=5).read().decode())" 2>/dev/null)" \
     && echo "$out" | grep -q '"ready":true'; then
    echo "    API ready."
    break
  fi
  sleep 5
done
echo "$out" | grep -q '"ready":true' || { "${COMPOSE[@]}" logs --tail 60 backend; fail "API did not become ready (logs above)."; }

"${COMPOSE[@]}" ps
echo
echo "CodeLens is running at https://${site}"
echo "(The first https request can take ~30 s while Caddy obtains the certificate.)"
echo "Logs:  docker compose -f docker-compose.yml -f docker-compose.staging.yml logs -f backend celery_worker"
