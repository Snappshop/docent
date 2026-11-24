#!/bin/sh
# Rebuild Hermes' mutable home from the image on every start, then run the chat gateway.
# Runtime state (sessions, logs, audit trail in state.db) stays on the volume; config never drifts from git.
set -eu

HERMES=/opt/hermes/.venv/bin/hermes
PYTHON=/opt/hermes/.venv/bin/python
: "${HERMES_HOME:?}" "${LLM_API_KEY:?}" "${LLM_BASE_URL:?}" "${LLM_MODEL:?}" \
  "${DOCENT_ACCESS:?}" "${DOCENT_MCP_URL:?}" "${DOCENT_MCP_TOKEN:?}"
export DOCENT_TIMEZONE="${DOCENT_TIMEZONE:-UTC}" DOCENT_WORKDAYS="${DOCENT_WORKDAYS:-mon,tue,wed,thu,fri}"
DOCENT_PLATFORM=$(printf '%s' "${DOCENT_PLATFORM:-mattermost}" | tr '[:upper:]' '[:lower:]')
export DOCENT_PLATFORM

# Exactly one chat platform per installation. Only its credentials stay in the environment, so Hermes can't
# start a second gateway on another platform. Placeholders that match no real chat keep empty lists closed:
# Hermes reads an empty chat allow-list as "every chat", and a missing home channel makes it ask people
# to /sethome. Nothing is ever delivered to a placeholder.
ALLOWED_CHATS="${DOCENT_ALLOWED_CHATS:-}"
HOME_CHAT="${DOCENT_HOME_CHAT:-}"
case "$DOCENT_PLATFORM" in
    mattermost)
        : "${MATTERMOST_URL:?}" "${MATTERMOST_TOKEN:?}"
        unset TELEGRAM_BOT_TOKEN BALE_BOT_TOKEN
        export MATTERMOST_ALLOWED_CHANNELS="${ALLOWED_CHATS:-no-channel}"
        export MATTERMOST_HOME_CHANNEL="${HOME_CHAT:-none}"
        export DOCENT_GATEWAY_PLATFORM=mattermost
        ;;
    telegram)
        : "${TELEGRAM_BOT_TOKEN:?}"
        unset MATTERMOST_TOKEN BALE_BOT_TOKEN
        API="${TELEGRAM_API_URL:-https://api.telegram.org}"
        # Hermes' direct-IP failover only applies to api.telegram.org, not to a self-hosted Bot API server.
        [ -z "${TELEGRAM_API_URL:-}" ] || export HERMES_TELEGRAM_DISABLE_FALLBACK_IPS=1
        export DOCENT_GATEWAY_PLATFORM=telegram
        ;;
    bale)
        # Bale's Bot API follows Telegram's, so it runs through Hermes' Telegram adapter.
        : "${BALE_BOT_TOKEN:?}"
        unset MATTERMOST_TOKEN
        export TELEGRAM_BOT_TOKEN="$BALE_BOT_TOKEN"
        unset BALE_BOT_TOKEN
        API="${BALE_API_URL:-https://tapi.bale.ai}"
        # Hermes' direct-IP failover only knows api.telegram.org.
        export HERMES_TELEGRAM_DISABLE_FALLBACK_IPS=1
        export DOCENT_GATEWAY_PLATFORM=telegram
        ;;
    *)
        echo "[docent] DOCENT_PLATFORM must be mattermost, telegram or bale (got '$DOCENT_PLATFORM')" >&2
        exit 1
        ;;
esac
if [ "$DOCENT_GATEWAY_PLATFORM" = telegram ]; then
    API="${API%/}"
    export TELEGRAM_BASE_URL="$API/bot" TELEGRAM_BASE_FILE_URL="$API/file/bot"
    export TELEGRAM_ALLOWED_CHATS="${ALLOWED_CHATS:-no-chat}"
    export TELEGRAM_HOME_CHANNEL="${HOME_CHAT:-none}"
else
    # Referenced by config.yaml's telegram block; unused while Telegram is off.
    export TELEGRAM_BASE_URL="" TELEGRAM_BASE_FILE_URL=""
fi

# /etc/hermes is also Hermes' managed scope: config.yaml there is pinned on top of this copy, and its ${VAR}
# references (LLM_*, DOCENT_TIMEZONE, DOCENT_MCP_*, TELEGRAM_BASE_*) are expanded from this process's env.
cp /etc/hermes/config.yaml /etc/hermes/SOUL.md "$HERMES_HOME/"

# Only code from the image runs: plugins and gateway hooks (trusted by placement) are replaced wholesale.
rm -rf "$HERMES_HOME/plugins" "$HERMES_HOME/hooks"
cp -R /etc/hermes/plugins "$HERMES_HOME/plugins"

# Allowed people come from access.users. Find each one's immutable chat user ID: the IDs are the gateway
# allow-list, and the id->person map tells docent-identity who is asking.
#   Mattermost: usernames, resolved to IDs through the API.
#   Telegram / Bale: numeric user IDs written in access (bots can't look up users by username).
ALLOWED_USERS=$("$PYTHON" - <<'PY'
import json, os, sys, urllib.request
platform = os.environ["DOCENT_PLATFORM"]
entries = {name: entry if isinstance(entry, dict) else {"projects": entry}
           for name, entry in json.loads(os.environ["DOCENT_ACCESS"]).items() if not name.startswith("@")}
users, missing = {}, []
if platform == "mattermost":
    handles = {str(entry.get("mattermost") or name): name for name, entry in entries.items()}
    request = urllib.request.Request(
        os.environ["MATTERMOST_URL"].rstrip("/") + "/api/v4/users/usernames", method="POST",
        data=json.dumps(sorted(handles)).encode(),
        headers={"Authorization": "Bearer " + os.environ["MATTERMOST_TOKEN"], "Content-Type": "application/json"},
    )
    users = {u["id"]: handles[u["username"]] for u in json.load(urllib.request.urlopen(request, timeout=30))
             if u["username"] in handles and not u.get("delete_at") and not u.get("is_bot")}
    missing = sorted(set(entries) - set(users.values()))
    why = "unknown or deactivated Mattermost users"
else:
    for name, entry in entries.items():
        value = str(entry.get(platform) or "").strip()
        if value.lstrip("-").isdigit():
            users[value] = name
        else:
            missing.append(name)
    why = f"no numeric '{platform}' user ID in access"
if missing:
    print(f"[docent] WARNING: skipped ({why}): {', '.join(missing)}", file=sys.stderr)
if not users:
    sys.exit(f"[docent] nobody in access.users can use Docent on {platform}")
with open(os.path.join(os.environ["HERMES_HOME"], "docent-users.json"), "w") as f:
    json.dump(users, f)
print(",".join(users))
PY
)
if [ "$DOCENT_GATEWAY_PLATFORM" = mattermost ]; then
    export MATTERMOST_ALLOWED_USERS="$ALLOWED_USERS"
else
    export TELEGRAM_ALLOWED_USERS="$ALLOWED_USERS"
fi
echo "[docent] platform: $DOCENT_PLATFORM" >&2

# The agent has no cron tool, so every job comes from jobs.sh: wipe and recreate.
rm -f "$HERMES_HOME/cron/jobs.json"
if [ -n "$HOME_CHAT" ]; then
    . /etc/hermes/jobs.sh
else
    echo "[docent] DOCENT_HOME_CHAT unset: scheduled channel posts disabled" >&2
fi

# MCP tools are discovered at gateway start, so wait for docent-mcp first.
"$PYTHON" - <<'PY'
import os, time, urllib.request
health = os.environ["DOCENT_MCP_URL"].rsplit("/mcp", 1)[0] + "/healthz"
for _ in range(60):
    try:
        urllib.request.urlopen(health, timeout=2)
        break
    except OSError:
        time.sleep(2)
else:
    raise SystemExit(f"[docent] docent-mcp not reachable at {health}")
PY

exec "$HERMES" gateway run
