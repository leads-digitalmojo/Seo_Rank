#!/usr/bin/env bash
# One-time VPS setup (docs/10). Ubuntu 24.04. Safe to run again.
#
#   sudo bash /opt/dhrona-seo/scripts/server-setup.sh <login user>
#
# <login user> is the account you SSH in as and deploy with (not root). It must
# already have your SSH key in ~/.ssh/authorized_keys.
#
# Installs Docker, ufw (22, 80, 443 only), fail2ban and automatic security updates;
# turns off SSH passwords and root login (only if the user has a key); blocks the
# crawler's network from private ranges and from the host; adds swap on small servers;
# and installs the nightly backup cron job. Prints PASS/FAIL/NOTE lines safe to paste.
set -euo pipefail

USER_NAME=${1:?usage: sudo bash scripts/server-setup.sh <login user>}
APP_DIR=$(cd "$(dirname "$0")/.." && pwd)
[ "$(id -u)" = "0" ] || { echo "Run with sudo."; exit 1; }
id "$USER_NAME" >/dev/null 2>&1 || { echo "No user $USER_NAME on this server."; exit 1; }
USER_HOME=$(getent passwd "$USER_NAME" | cut -d: -f6)
export DEBIAN_FRONTEND=noninteractive

echo "==> Packages"
apt-get update -q
apt-get install -y -q ca-certificates curl git ufw fail2ban unattended-upgrades >/dev/null

if ! command -v docker >/dev/null; then
    echo "==> Docker (official repository)"
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    # shellcheck source=/dev/null
    codename=$(. /etc/os-release && echo "$VERSION_CODENAME")
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $codename stable" \
        > /etc/apt/sources.list.d/docker.list
    apt-get update -q
    apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >/dev/null
fi
systemctl enable --now docker >/dev/null
usermod -aG docker "$USER_NAME"
chown -R "$USER_NAME:$USER_NAME" "$APP_DIR"
install -d -m 700 -o "$USER_NAME" -g "$USER_NAME" "$APP_DIR/infra/rclone"

echo "==> Firewall (ufw): SSH, HTTP, HTTPS only"
ufw default deny incoming >/dev/null
ufw default allow outgoing >/dev/null
ufw allow OpenSSH >/dev/null
ufw allow 80/tcp >/dev/null
ufw allow 443/tcp >/dev/null
ufw allow 443/udp >/dev/null
ufw --force enable >/dev/null

echo "==> Crawler network firewall"
# The worker's egress bridge (br-seo-egress, see infra/docker-compose.yml) may reach the
# public internet only. Forwarded traffic to private ranges is dropped (DOCKER-USER),
# and so is traffic to the host itself (INPUT). Re-applied at boot after Docker starts.
cat > /usr/local/sbin/dhrona-egress-firewall <<'RULES'
#!/bin/sh
set -e
BRIDGE=br-seo-egress
RANGES="10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 127.0.0.0/8 100.64.0.0/10 0.0.0.0/8 224.0.0.0/4 240.0.0.0/4"
iptables -N DOCKER-USER 2>/dev/null || true
for range in $RANGES; do
    iptables -C DOCKER-USER -i "$BRIDGE" -d "$range" -j DROP 2>/dev/null \
        || iptables -I DOCKER-USER -i "$BRIDGE" -d "$range" -j DROP
done
iptables -C INPUT -i "$BRIDGE" -j DROP 2>/dev/null || iptables -I INPUT -i "$BRIDGE" -j DROP
RULES
chmod 755 /usr/local/sbin/dhrona-egress-firewall
cat > /etc/systemd/system/dhrona-egress-firewall.service <<'UNIT'
[Unit]
Description=Block the crawler network from private addresses and the host
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/dhrona-egress-firewall
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now dhrona-egress-firewall >/dev/null
systemctl restart dhrona-egress-firewall

echo "==> Automatic security updates and fail2ban"
systemctl enable --now unattended-upgrades fail2ban >/dev/null

echo "==> Swap"
mem_mb=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
if [ "$(swapon --show | wc -l)" = "0" ] && [ "$mem_mb" -lt 7000 ]; then
    fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
    grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
    echo "NOTE added 2 GB swap (server has ${mem_mb} MB RAM; builds need room)"
fi

echo "==> Nightly backup at 02:30 UTC"
touch /var/log/dhrona-backup.log
chown "$USER_NAME:$USER_NAME" /var/log/dhrona-backup.log
cat > /etc/cron.d/dhrona-backup <<CRON
# Nightly encrypted database backup to Google Drive (scripts/backup/backup-db.sh).
CRON_TZ=UTC
30 2 * * * $USER_NAME cd $APP_DIR/infra && docker compose --profile tools run --rm backup >> /var/log/dhrona-backup.log 2>&1
CRON
chmod 644 /etc/cron.d/dhrona-backup
cat > /etc/logrotate.d/dhrona-backup <<'ROTATE'
/var/log/dhrona-backup.log {
    monthly
    rotate 6
    compress
    missingok
    notifempty
}
ROTATE

echo "==> SSH"
keys="$USER_HOME/.ssh/authorized_keys"
if [ -s "$keys" ]; then
    cat > /etc/ssh/sshd_config.d/99-dhrona.conf <<'SSHD'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
SSHD
    if sshd -t; then
        systemctl reload ssh
        echo "PASS SSH: keys only, no root login. Keep this session open and test a NEW login before closing it."
    else
        rm -f /etc/ssh/sshd_config.d/99-dhrona.conf
        echo "FAIL SSH config test failed; SSH settings left unchanged"
    fi
else
    echo "NOTE $USER_NAME has no SSH key yet; passwords and root login left ON. Add a key, then run this again."
fi

echo "==> Checks"
docker compose version >/dev/null && echo "PASS docker compose installed" || echo "FAIL docker compose missing"
ufw status | grep -q "Status: active" && echo "PASS ufw active" || echo "FAIL ufw not active"
iptables -C INPUT -i br-seo-egress -j DROP 2>/dev/null && echo "PASS crawler firewall rules loaded" || echo "FAIL crawler firewall rules missing"
# The private-range rules only work if Docker sends forwarded traffic through DOCKER-USER.
iptables -C FORWARD -j DOCKER-USER 2>/dev/null && echo "PASS Docker uses the DOCKER-USER chain" \
    || echo "FAIL Docker does not use DOCKER-USER (iptables backend off?): crawler private-range rules inactive"
systemctl is-active --quiet fail2ban && echo "PASS fail2ban running" || echo "FAIL fail2ban not running"
echo "Done. Log out and back in as $USER_NAME so the docker group applies."
