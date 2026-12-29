#!/usr/bin/env bash
#
# install_service.sh — install / refresh the systemd units of the bot.
#
#     sudo bash /opt/yukla-bot/scripts/install_service.sh
#
#   * yukla-bot.service          the bot itself, sandboxed: it can only write to
#                                data/, downloads/, logs/ and cookies.txt, has no
#                                privileges, a memory limit, and cannot reach
#                                private / cloud-metadata addresses;
#   * yukla-bot-update.service   (root) follows GitHub;
#   * yukla-ytdlp-update.service (root) weekly yt-dlp update.
#
# The two root jobs run from root-owned copies in /usr/local/lib/yukla-bot, so
# a compromised bot cannot edit what root executes. Read a change of those
# scripts before re-running this. Idempotent; does NOT start or restart the bot.

set -euo pipefail

APP_DIR="${APP_DIR:-/opt/yukla-bot}"
RUN_USER="${RUN_USER:-botuser}"
LIB_DIR=/usr/local/lib/yukla-bot
ROOT_STATE=/var/lib/yukla-bot-updater
UNIT_DIR="${UNIT_DIR:-/etc/systemd/system}"

[[ "$EUID" -eq 0 ]] || { echo "run as root (sudo)" >&2; exit 1; }
[[ -f "$APP_DIR/bot.py" ]] || { echo "$APP_DIR is not the bot folder" >&2; exit 1; }
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

install -d -m 755 -o root -g root "$LIB_DIR"
install -d -m 700 -o root -g root "$ROOT_STATE"
install -m 755 -o root -g root "$SRC/auto_update.sh" "$SRC/update_ytdlp.sh" "$LIB_DIR/"

# Folders the sandbox opens for writing must exist. The database holds user
# data: nobody else on the server may read it.
for d in data downloads logs; do
    install -d -m 700 -o "$RUN_USER" -g "$RUN_USER" "$APP_DIR/$d"
done
find "$APP_DIR/data" -maxdepth 1 -type f -name 'bot.db*' -exec chmod 600 {} +
for f in .env cookies.txt; do
    if [[ -f "$APP_DIR/$f" ]]; then chmod 600 "$APP_DIR/$f"; fi
done

cat > "$UNIT_DIR/yukla-bot.service" <<EOF
[Unit]
Description=Yukla Telegram Bot
After=network-online.target postgresql.service
Wants=network-online.target

[Service]
Type=simple
User=${RUN_USER}
WorkingDirectory=${APP_DIR}
# The "-" prefix means "do not fail if the file is missing"; bot.py also
# reads .env itself via python-dotenv, so this is belt-and-braces.
EnvironmentFile=-${APP_DIR}/.env
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart=${APP_DIR}/.venv/bin/python bot.py
Restart=always
RestartSec=5
UMask=0077

# --- Resources: never starve the other services on the server ------------- #
MemoryMax=650M
TasksMax=256

# --- Sandbox --------------------------------------------------------------- #
# The code, .venv and scripts are read-only for the running bot.
# cookies.txt is mounted as a single file: after REPLACING it (mv / install),
# restart the bot so it sees the new one.
ProtectSystem=strict
ReadWritePaths=${APP_DIR}/data ${APP_DIR}/downloads ${APP_DIR}/logs -${APP_DIR}/cookies.txt
ProtectHome=true
PrivateTmp=true
PrivateDevices=true
NoNewPrivileges=true
CapabilityBoundingSet=
AmbientCapabilities=
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectKernelLogs=true
ProtectControlGroups=true
ProtectClock=true
ProtectHostname=true
RestrictNamespaces=true
RestrictRealtime=true
RestrictSUIDSGID=true
RemoveIPC=true
LockPersonality=true
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
SystemCallArchitectures=native
SystemCallFilter=@system-service
SystemCallErrorNumber=EPERM
# (No MemoryDenyWriteExecute: bun / deno compile JavaScript at run time.)
# A link must never reach the private network or the cloud metadata service.
# Loopback stays open: DNS (systemd-resolved) and the WARP proxy live there.
IPAddressDeny=10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10 fc00::/7 fe80::/10

[Install]
WantedBy=multi-user.target
EOF

cat > "$UNIT_DIR/yukla-bot-update.service" <<EOF
[Unit]
Description=Yukla Bot: pull updates from GitHub
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/bin/bash ${LIB_DIR}/auto_update.sh
TimeoutStartSec=15min
EOF
cat > "$UNIT_DIR/yukla-bot-update.timer" <<'EOF'
[Unit]
Description=Yukla Bot: check GitHub for updates every minute

[Timer]
OnBootSec=2min
OnUnitActiveSec=1min
AccuracySec=10s

[Install]
WantedBy=timers.target
EOF
cat > "$UNIT_DIR/yukla-ytdlp-update.service" <<EOF
[Unit]
Description=Yukla Bot: update yt-dlp (smoke-tested, rolls back on failure)
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/bin/bash ${LIB_DIR}/update_ytdlp.sh
TimeoutStartSec=30min
EOF
# Mondays 00:30 UTC = 05:30 Tashkent: the quietest hour.
cat > "$UNIT_DIR/yukla-ytdlp-update.timer" <<'EOF'
[Unit]
Description=Yukla Bot: weekly yt-dlp update

[Timer]
OnCalendar=Mon *-*-* 00:30:00 UTC
Persistent=true
RandomizedDelaySec=10min

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
echo "units installed; apply to the running bot with: systemctl restart yukla-bot"
