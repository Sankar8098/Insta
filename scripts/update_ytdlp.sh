#!/usr/bin/env bash
#
# update_ytdlp.sh — keep yt-dlp fresh without ever breaking the bot.
#
# YouTube changes often and an old yt-dlp then fails every download, so the
# server updates it weekly (yukla-ytdlp-update.timer). Flow:
#   1. note the installed yt-dlp / yt-dlp-ejs versions;
#   2. pip install -U both (as the bot user); nothing new -> stop;
#   3. smoke test in a fresh process: a real YouTube metadata extraction with
#      the bot's cookies / proxy (services.health probe);
#   4. pass -> restart the bot, wait for "Run polling";
#      fail at any step -> reinstall the old versions (and restart if needed);
#   5. tell the admin on Telegram what happened.
#
# Usage (root):
#     systemctl start yukla-ytdlp-update      # update now
#     bash scripts/install_service.sh         # install / refresh the weekly timer
#
# systemd runs the root-owned copy in /usr/local/lib/yukla-bot (see
# auto_update.sh for why), not this file.
#
# Shares a lock with auto_update.sh, so a git deploy and this update never
# restart the bot at the same time.

set -euo pipefail

main() {
    local APP_DIR="${APP_DIR:-/opt/yukla-bot}"
    local SERVICE="${SERVICE:-yukla-bot}"
    local RUN_USER="${RUN_USER:-botuser}"
    local STATE_DIR="${STATE_DIR:-/var/lib/yukla-bot}"
    local PY="$APP_DIR/.venv/bin/python"
    local PKGS=(yt-dlp yt-dlp-ejs)

    log() { echo "[ytdlp-update] $*"; }
    as_user() { setpriv --reuid="$RUN_USER" --regid="$RUN_USER" --init-groups env HOME="$STATE_DIR" "$@"; }

    # Root-only folder: the bot user must not be able to swap the lock file.
    local ROOT_STATE="${ROOT_STATE:-/var/lib/yukla-bot-updater}"
    install -d -m 700 "$ROOT_STATE"
    exec 9>"$ROOT_STATE/update.lock"
    flock -w 900 9 || { log "another update is running; skipped"; return 0; }

    cd "$APP_DIR"
    version() { as_user "$PY" -m pip show "$1" 2>/dev/null | awk '/^Version:/{print $2}'; }
    local -A old=()
    local -A new=()
    local p
    for p in "${PKGS[@]}"; do old[$p]="$(version "$p")"; done

    if ! as_user "$PY" -m pip install -q -U --disable-pip-version-check "${PKGS[@]}"; then
        log "pip install -U failed (network?) — nothing changed"
        return 0
    fi
    for p in "${PKGS[@]}"; do new[$p]="$(version "$p")"; done

    local summary="" changed=0
    for p in "${PKGS[@]}"; do
        if [[ "${old[$p]}" != "${new[$p]}" ]]; then
            changed=1
            summary+="$p ${old[$p]} -> ${new[$p]}"$'\n'
        fi
    done
    if [[ "$changed" == 0 ]]; then
        log "already up to date (yt-dlp ${new[yt-dlp]})"
        return 0
    fi
    log "updated: $(echo "$summary" | tr '\n' ' ')"

    pin_old() {
        local specs=()
        for p in "${PKGS[@]}"; do [[ -n "${old[$p]}" ]] && specs+=("$p==${old[$p]}"); done
        as_user "$PY" -m pip install -q --disable-pip-version-check "${specs[@]}"
    }

    # Smoke test in a new process (the running bot still has the old module).
    local probe
    # FORCE_SMOKE_FAIL=1: exercise the rollback path (testing only).
    if [[ -n "${FORCE_SMOKE_FAIL:-}" ]] || ! probe="$(cd "$APP_DIR" && as_user timeout 180 "$PY" -c '
import sys
from services.health import _probe_sync
err = _probe_sync()
print(err or "OK")
sys.exit(0 if err is None else 1)
' 2>&1 | tail -1)"; then
        probe="${probe:-forced failure (FORCE_SMOKE_FAIL)}"
        log "smoke test FAILED with the new version: $probe"
        pin_old
        log "ROLLBACK: old versions reinstalled; bot untouched"
        notify "⚠️ yt-dlp yangilanmadi (yangi versiya sinovdan o'tmadi), eski versiya qoldirildi.
${summary}Xato: ${probe:0:300}"
        return 1
    fi
    log "smoke test OK"

    local since
    since="$(date '+%Y-%m-%d %H:%M:%S')"
    systemctl restart "$SERVICE"
    for _ in $(seq 1 36); do
        sleep 5
        if journalctl -u "$SERVICE" --since "$since" -o cat | grep -q "Run polling"; then
            log "OK: bot running with yt-dlp ${new[yt-dlp]}"
            notify "✅ yt-dlp yangilandi va sinovdan o'tdi:
${summary}"
            return 0
        fi
    done
    log "bot did not start with the new version — rolling back"
    pin_old
    since="$(date '+%Y-%m-%d %H:%M:%S')"
    systemctl restart "$SERVICE"
    notify "⚠️ yt-dlp yangilangach bot ishga tushmadi, eski versiyaga qaytarildi.
${summary}"
    return 1
}

# Telegram message to the admin (best effort; token stays on the server).
notify() {
    local env_file="${APP_DIR:-/opt/yukla-bot}/.env" token admin
    [[ -z "${NO_NOTIFY:-}" ]] || { echo "[ytdlp-update] (notify skipped) $1"; return 0; }
    token="$(as_user grep -E '^BOT_TOKEN=' "$env_file" | head -1 | cut -d= -f2- | tr -d "\"'\r")"
    admin="$(as_user grep -E '^ADMIN_ID=' "$env_file" | head -1 | cut -d= -f2- | tr -d "\"'\r ")"
    [[ -n "$token" && -n "$admin" ]] || return 0
    # The URL holds the token: pass it on stdin, not in the process list.
    printf 'url = "https://api.telegram.org/bot%s/sendMessage"\n' "$token" | curl -s -m 20 -o /dev/null -K - \
        --data-urlencode "chat_id=${admin}" --data-urlencode "text=$1" || true
}

main "$@"
exit $?
