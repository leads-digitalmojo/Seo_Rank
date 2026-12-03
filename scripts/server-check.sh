#!/usr/bin/env bash
# Checks on the VPS after a deploy (run by scripts/deploy.sh; safe to run any time):
#   bash /opt/dhrona-seo/scripts/server-check.sh
# Prints PASS/FAIL lines that are safe to paste: no secrets, no addresses.
set -uo pipefail
cd "$(dirname "$0")/../infra" || exit 1
failed=0
pass() { echo "PASS $1"; }
fail() { echo "FAIL $1"; failed=1; }

for service in caddy web api worker redis; do
    state=$(docker compose ps --format '{{.State}}' "$service" 2>/dev/null | head -1)
    if [ "$state" = "running" ]; then
        pass "$service is running"
    else
        fail "$service is ${state:-not running}"
    fi
done

# From inside the worker (the crawler): internet yes; metadata, host and private ranges no.
docker compose exec -T worker python - <<'PY' || failed=1
import socket, struct

def connects(host, port):
    try:
        with socket.create_connection((host, port), timeout=4):
            return True
    except OSError:
        return False

def gateway():
    with open("/proc/net/route") as f:
        for line in f.readlines()[1:]:
            fields = line.split()
            if fields[1] == "00000000":
                return socket.inet_ntoa(struct.pack("<L", int(fields[2], 16)))
    return None

results = []
results.append(("worker reaches the internet (example.com:443)", connects("example.com", 443)))
results.append(("worker reaches redis on the internal network", connects("redis", 6379)))
# Metadata and 10.0.0.1 also "pass" where nothing listens there; the host check below
# is the one that proves the firewall is active.
results.append(("worker cannot reach cloud metadata (169.254.169.254)", not connects("169.254.169.254", 80)))
gw = gateway()
results.append(("worker cannot reach the host (SSH on its gateway)", gw is not None and not connects(gw, 22)))
results.append(("worker cannot reach private ranges (10.0.0.1)", not connects("10.0.0.1", 80)))
bad = False
for name, ok in results:
    print(("PASS " if ok else "FAIL ") + name)
    bad = bad or not ok
raise SystemExit(1 if bad else 0)
PY

# Backups are set up after the first deploy (DEPLOY.md, step 7): a NOTE until then.
if [ -f rclone/rclone.conf ] && grep -q '^BACKUP_AGE_RECIPIENT=age1' .env; then
    pass "backups: Google Drive and encryption key configured"
else
    echo "NOTE backups not configured yet (DEPLOY.md, step 7)"
fi
if [ -f /etc/cron.d/dhrona-backup ]; then pass "backups: nightly cron installed"; else fail "backups: cron missing (run server-setup.sh)"; fi

exit $failed
