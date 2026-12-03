#!/usr/bin/env bash
# Deploy what is on origin/main to the VPS (docs/10 "Updates and deploys").
#
#   make deploy HOST=<user>@<server> [APP_DIR=/opt/dhrona-seo]
#
# Run from this machine. It refuses unless the working tree is clean, HEAD is pushed,
# and CI passed for that commit, so the server only ever builds what CI tested.
# Then it copies the local-only deploy files (infra/docker-compose.yml, infra/Caddyfile),
# and on the server: checks out the commit, builds, migrates, restarts, and checks.
# It never creates, copies or prints infra/.env. Do not add `set -x`.
set -euo pipefail

HOST=${1:?usage: scripts/deploy.sh <user>@<server> [app dir]}
APP_DIR=${2:-/opt/dhrona-seo}
cd "$(dirname "$0")/.."

for f in infra/docker-compose.yml infra/Caddyfile; do
    [ -f "$f" ] || { echo "missing $f (local deploy file)"; exit 1; }
done
git fetch --quiet origin main
if ! git diff --quiet HEAD; then
    echo "Commit or stash your changes first."; exit 1
fi
SHA=$(git rev-parse origin/main)
if [ "$(git rev-parse HEAD)" != "$SHA" ]; then
    echo "HEAD is not origin/main. Push (or check out main) first: deploys ship what CI tested."
    exit 1
fi
CI=$(gh run list --commit "$SHA" --workflow CI --json conclusion --jq '.[0].conclusion' 2>/dev/null || true)
if [ "$CI" != "success" ]; then
    echo "CI for ${SHA:0:7} is '${CI:-not found}', not success. Wait for it, or fix it first."
    exit 1
fi

echo "==> Deploying ${SHA:0:7} to $HOST:$APP_DIR"
scp -q infra/docker-compose.yml infra/Caddyfile "$HOST:$APP_DIR/infra/"

# shellcheck disable=SC2087  # the variables are passed as arguments, not expanded here
ssh "$HOST" bash -s -- "$APP_DIR" "$SHA" <<'REMOTE'
set -euo pipefail
APP_DIR=$1
SHA=$2
cd "$APP_DIR"
git fetch --quiet origin
git checkout --quiet --detach "$SHA"
cd infra
if [ ! -f .env ]; then
    echo "infra/.env is missing on the server. Create it first (DEPLOY.md, step 4)."
    exit 1
fi

echo "==> Building images"
docker compose build --pull --quiet
docker compose --profile tools build --quiet backup

echo "==> Running database migrations"
docker compose run --rm --no-deps api alembic -c apps/api/alembic.ini upgrade head

echo "==> Starting services"
docker compose up -d --remove-orphans

echo "==> Waiting for the API"
for _ in $(seq 1 30); do
    if docker compose exec -T api python -c "import urllib.request,sys;sys.exit(0 if b'\"ok\"' in urllib.request.urlopen('http://localhost:8000/health').read() else 1)" 2>/dev/null; then
        ok=1; break
    fi
    sleep 2
done
if [ -z "${ok:-}" ]; then
    echo "The API did not report ok. Last log lines:"
    docker compose logs --tail 40 api
    exit 1
fi

DOMAIN=$(sed -n 's/^DOMAIN=//p' .env | tr -d '[:space:]')
# On the first deploy Caddy is still getting the certificate: allow about 90 seconds.
public_ok=
for _ in $(seq 1 18); do
    if curl -fsS --max-time 10 "https://$DOMAIN/health" 2>/dev/null | grep -q '"status":"ok"'; then
        public_ok=1; break
    fi
    sleep 5
done
if [ -n "$public_ok" ]; then
    echo "PASS https://$DOMAIN/health is ok"
else
    echo "FAIL https://$DOMAIN/health is not ok (DNS, firewall or certificate?). Caddy says:"
    docker compose logs --tail 20 caddy
    exit 1
fi

bash ../scripts/server-check.sh
docker image prune -f >/dev/null
echo "==> Deployed $(git rev-parse --short HEAD)"
REMOTE
