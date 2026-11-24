"""Stamp the real sender on every docent-mcp call, signed, so the model can't choose who it is.

docent-mcp maps the caller to the projects it may read (access.users in the chart values) and rejects
calls whose proof doesn't match. The sender comes from the gateway session (chat user ID -> person map
resolved at boot by entrypoint.sh), never from the model's arguments.
"""

import functools
import hashlib
import hmac
import json
import os

from gateway.session_context import get_session_env

PREFIX = "mcp__docent__"
SCHEDULER = "@scheduler"  # cron runs (platform "", no user) and the in-pod CLI


@functools.cache
def _usernames():
    with open(os.path.join(os.environ["HERMES_HOME"], "docent-users.json")) as f:
        return json.load(f)  # {chat user id: person name in access}


def resolve_caller(platform, user_id):
    """Who is asking, or None to block."""
    # Only the platform this installation runs on (Bale runs through Hermes' Telegram adapter).
    if platform and platform == os.environ.get("DOCENT_GATEWAY_PLATFORM", "mattermost"):
        return _usernames().get(str(user_id)) if user_id else None
    if platform in ("", "cli") and not user_id:
        return SCHEDULER
    return None


def stamp(tool_name, args, task_id="", **kwargs):
    if not tool_name.startswith(PREFIX):
        return None
    caller = resolve_caller(get_session_env("HERMES_SESSION_PLATFORM"), get_session_env("HERMES_SESSION_USER_ID"))
    if caller is None:
        return {"action": "block", "message": "Review tools are not available to you."}
    proof = hmac.new(os.environ["DOCENT_MCP_TOKEN"].encode(), caller.encode(), hashlib.sha256).hexdigest()
    return {"action": "modify", "args": {"caller": caller, "caller_proof": proof}}


def register(ctx):
    ctx.register_hook("pre_tool_call", stamp)
