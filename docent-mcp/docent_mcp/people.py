"""Who may use Docent: people, their GitLab projects, and who they are on the chat platform.

DOCENT_ACCESS (JSON), keyed by a person's name:
  {
    "alice": ["group/repo"],                       # short form: same name in GitLab and Mattermost
    "bob": {"gitlab": "bsmith",                    # GitLab username, if it differs from the name
            "mattermost": "bob.smith",             # Mattermost username, if it differs from the name
            "telegram": 123456789,                 # Telegram numeric user ID
            "bale": 987654321,                     # Bale numeric user ID
            "projects": ["group/repo"]},
    "@scheduler": ["group/repo"]                   # projects covered by the scheduled channel posts
  }

DOCENT_PLATFORM picks the chat platform (mattermost, telegram or bale). On Telegram and Bale a person
needs their numeric user ID for that platform; people without one can't use the bot or get DMs there.
"""

import json
import os

PLATFORMS = ("mattermost", "telegram", "bale")
PLATFORM = (os.environ.get("DOCENT_PLATFORM") or "mattermost").strip().lower()
if PLATFORM not in PLATFORMS:
    raise ValueError(f"DOCENT_PLATFORM must be one of {', '.join(PLATFORMS)}; got {PLATFORM!r}")
SCHEDULER = "@scheduler"  # scheduled jobs and the in-pod CLI; never a chat user

_ENTRIES = {name: entry if isinstance(entry, dict) else {"projects": entry}
            for name, entry in json.loads(os.environ.get("DOCENT_ACCESS") or "{}").items()}
ACCESS = {name: list(entry.get("projects") or []) for name, entry in _ENTRIES.items()}
PROJECTS = sorted({project for projects in ACCESS.values() for project in projects})
GITLAB_USERNAME = {name: entry.get("gitlab") or name for name, entry in _ENTRIES.items() if name != SCHEDULER}
_BY_GITLAB = {gitlab.lower(): name for name, gitlab in GITLAB_USERNAME.items()}


def person_of(gitlab_username):
    """The person (access key) with this GitLab username, or None. GitLab usernames ignore case."""
    return _BY_GITLAB.get(gitlab_username.lower())


def chat_id(person, platform=None):
    """Who `person` is on the chat platform: a Mattermost username, or a Telegram/Bale user ID (as a string).

    None when they have no identity there (then they can't use the bot or get DMs on that platform).
    """
    platform = platform or PLATFORM
    entry = _ENTRIES.get(person)
    if entry is None or person == SCHEDULER:
        return None
    if platform == "mattermost":
        return str(entry.get("mattermost") or person)
    value = entry.get(platform)
    return str(value).strip() if value not in (None, "") else None


def mention(person):
    """How to refer to `person` in chat: an @mention on Mattermost, their name elsewhere (no usernames known)."""
    if person is None:
        return None
    return f"@{chat_id(person, 'mattermost')}" if PLATFORM == "mattermost" else person


def recipients():
    """People who can receive DMs on the current platform."""
    return {name for name in _ENTRIES if name != SCHEDULER and chat_id(name)}
