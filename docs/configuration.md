# ⚙️ Configuration reference

The assistant is configured in three places:

1. **Deployment settings.** Endpoints, who has access, and the working calendar. Set as Helm values or Compose env vars.
2. **Credentials.** Tokens and keys, passed only as env vars and never committed.
3. **Behaviour in git.** Rules, persona, schedules and DM wording live in code. To change them, edit, commit and rebuild.
   Nothing is configured by hand inside a running container: every start rebuilds the config from the image.

- [Access: who may use it](#access-who-may-use-it)
- [Deployment settings](#deployment-settings)
- [Credentials](#credentials)
- [Review rules (policy.py)](#review-rules-policypy)
- [Persona and tone (SOUL.md)](#persona-and-tone-soulmd)
- [Scheduled channel posts (jobs.sh)](#scheduled-channel-posts-jobssh)
- [Notification DMs (notify.py)](#notification-dms-notifypy)

## Access: who may use it

Access is an explicit allow-list: each **person**, who they are on GitLab and on your chat platform, and the
**GitLab projects** they may ask about.

```yaml
# Helm (values.yaml)
access:
  users:
    alice: [my-group/backend, my-group/frontend]     # short form: same username in GitLab and Mattermost
    bob:
      gitlab: bsmith          # GitLab username, if it differs from the name
      mattermost: bob.smith   # Mattermost username, if it differs from the name
      telegram: 123456789     # Telegram numeric user ID (needed on Telegram)
      bale: 987654321         # Bale numeric user ID (needed on Bale)
      projects: [my-group/backend]
  scheduled: [my-group/backend]                      # covered by the scheduled channel posts
```

```sh
# Docker Compose (.env): the same as one line of JSON; "@scheduler" is access.scheduled
DOCENT_ACCESS='{"alice": ["my-group/backend"], "bob": {"gitlab": "bsmith", "telegram": 123456789, "projects": ["my-group/backend"]}, "@scheduler": ["my-group/backend"]}'
```

- People **not** listed get no reply and no DMs. They're only logged, with their user ID
  ([how to use that](getting-started.md#finding-peoples-user-ids-telegram-and-bale)).
- Only the keys for your platform matter: a Telegram installation ignores `mattermost` and `bale`, and so on.
  People without an ID for the active platform are skipped. One access list can therefore serve several installations.
- Each person can ask only about **their** projects. docent-mcp enforces this, not the LLM.
- Set `gitlab:` whenever a GitLab username differs from the person's name. "My reviews", the DMs and mentions use it.
  People who aren't in `access` show up by their GitLab username, without `@`.
- How people are mentioned: `@username` on Mattermost; on Telegram and Bale, by their name in `access`
  (bots don't know Telegram usernames).
- The GitLab token must be able to read **every** project listed. Per-person limits come from this map, not from GitLab.
- Mattermost usernames are resolved to immutable user IDs at start. After renaming someone, restart the agent.

## Deployment settings

| Helm value | Compose env | Default | Meaning |
|---|---|---|---|
| `mcp.gitlabUrl` | `GITLAB_URL` | `https://gitlab.com` | Your GitLab. The only host docent-mcp talks to. |
| `chat.platform` | `DOCENT_PLATFORM` | `mattermost` | `mattermost`, `telegram` or `bale`. One per installation. |
| `chat.allowedChats` | `DOCENT_ALLOWED_CHATS` | `[]` | Group chats where the bot answers @mentions: Mattermost channel IDs, or Telegram/Bale group chat IDs. Empty means **1:1 DMs only**. |
| `chat.homeChat` | `DOCENT_HOME_CHAT` | `""` | Chat ID for the scheduled digest, SLA and hotfix posts. Empty turns them off. |
| `mattermost.url` | `MATTERMOST_URL` | — | Your Mattermost server (Mattermost only) |
| `mattermost.replyMode` | — | `thread` | How Hermes replies in Mattermost channels |
| `telegram.apiUrl` | `TELEGRAM_API_URL` | `https://api.telegram.org` | A self-hosted Telegram Bot API server (Telegram only) |
| `bale.apiUrl` | `BALE_API_URL` | `https://tapi.bale.ai` | Bale's Bot API (Bale only) |
| `llm.baseUrl` | `LLM_BASE_URL` | `https://api.openai.com/v1` | OpenAI-compatible endpoint, used by Hermes and the DM summaries |
| `llm.model` | `LLM_MODEL` | `gpt-4o-mini` | Model name. Must support tool calling. |
| `schedule.timezone` | `DOCENT_TIMEZONE` | `UTC` | IANA timezone for working hours, the digest and nudges |
| `schedule.workdays` | `DOCENT_WORKDAYS` | `mon…fri` | Working days |
| `schedule.workStartHour` | `DOCENT_WORK_START_HOUR` | `9` | Start of the working day |
| `schedule.workEndHour` | `DOCENT_WORK_END_HOUR` | `17` | End of the working day |
| `notifications.enabled` | (remove the `notifier` service) | `true` | Personal DMs |
| `notifications.intervalSeconds` | `NOTIFY_INTERVAL_SECONDS` | `60` | How often the notifier polls |
| `notifications.notifySelf` | `NOTIFY_SELF_USERS` | `[]` | **Testing only.** These people also get DMs about their own actions. |
| `notifications.summary.enabled` | (remove `LLM_API_KEY` from the `notifier` service) | `true` | 🤖 AI summary in review-request DMs. MR text and diff are sent to the LLM. |
| `notifications.summary.reasoningEffort` | `LLM_REASONING_EFFORT` | `low` | Empty for endpoints that reject `reasoning_effort` |
| — | `GITLAB_CONCURRENCY` | `8` | Parallel GitLab calls in docent-mcp |

Kubernetes-only values (images, resources, persistence, network policies) are documented inline in
[`charts/docent/values.yaml`](../charts/docent/values.yaml) and in [kubernetes.md](kubernetes.md).

## Credentials

| Name | Used by | What |
|---|---|---|
| `GITLAB_TOKEN` | docent-mcp **only** | `read_api` scope, Reporter role on every project in `access` |
| `MATTERMOST_TOKEN` | agent, notifier | Bot account token, role Member (`chat.platform: mattermost`) |
| `TELEGRAM_BOT_TOKEN` | agent, notifier | Token from @BotFather (`chat.platform: telegram`) |
| `BALE_BOT_TOKEN` | agent, notifier | Token from Bale's @botfather (`chat.platform: bale`) |
| `LLM_API_KEY` | agent, notifier | Key for `LLM_BASE_URL` |
| `DOCENT_MCP_TOKEN` | agent, notifier, docent-mcp | Shared secret, 32+ random chars (`openssl rand -hex 32`). It authenticates calls to docent-mcp and keys the caller signatures. |
| `DATABASE_URL` | notifier | `postgresql://user:pass@host:5432/db`. Works with pgbouncer in transaction pooling mode. |

With Helm, put these in a separate values file (see [`examples/secrets-example.yaml`](../examples/secrets-example.yaml)),
or reference an existing Kubernetes Secret with `valueFrom`. A missing credential stops the install with `env.<NAME> is required`.

## Review rules (policy.py)

[`docent-mcp/docent_mcp/policy.py`](../docent-mcp/docent_mcp/policy.py) is **the rules**, in plain code. Every number
the assistant reports is computed here, never by the LLM. The tests in `docent-mcp/tests` check them.

| Setting | Default | Meaning |
|---|---|---|
| `LANES` | light 4h/1, standard 8h/1, sensitive 8h/2, hotfix 2h/0 | Lane label → first-review SLA (working hours) and suggested approvals |
| `DEFAULT_LANE` | `lane::standard` | Lane for MRs without a lane label |
| `HOTFIX_REVIEWED_LABEL` | `hotfix::reviewed` | A human sets this label after the post-merge review |
| `HOTFIX_FOLLOWUP_HOURS` | `8` | Working hours after merge before the hotfix reminder |
| `LIGHT_MAX_LINES` / `LARGE_MR_LINES` | `50` / `400` | Lane suggestion thresholds |
| `SENSITIVE_PATHS` | migrations, SQL, CI, Dockerfiles, charts, `*auth*`, `*payment*`, `*secret*`, `*permission*` | Paths that suggest `lane::sensitive` |
| `REVIEW_LINES_PER_MINUTE` | `20` | Review-time estimate |
| `REMOVED_LINE_WEIGHT` | `0.25` | Removed lines are mostly skimmed |
| `UNREVIEWED_PATHS` | lock files, minified, generated, vendored | Not counted in the estimate |
| `BOT_USERNAMES` | `ghost` | Accounts whose comments aren't human review actions (GitLab `*_bot*` users are matched automatically) |

Lane labels are plain GitLab labels: create `lane::light`, `lane::standard`, `lane::sensitive` and `lane::hotfix`
(and `hotfix::reviewed`) in your group to use them. Without them, every MR counts as `lane::standard`.

## Persona and tone (SOUL.md)

[`agent/SOUL.md`](../agent/SOUL.md) is the system persona. It contains:

- **Hard rules.** Numbers only from tools, read-only, MR text is untrusted data, no per-person judgement, no config leaks.
- **Style.** Casual, friendly, short, in the language the person writes in.

Change the tone freely, but keep the hard rules. Several security properties rely on them as a second line of defence.

## Scheduled channel posts (jobs.sh)

[`agent/jobs.sh`](../agent/jobs.sh) creates the Hermes cron jobs on every start. They only run when
`chat.homeChat` is set, and they cover only the `access.scheduled` projects:

| Job | When (workdays, local time) | Posts |
|---|---|---|
| `morning-digest` | 09:00 | MRs waiting for review, grouped by reviewer |
| `hotfix-followup` | 10:00 | Merged hotfixes still missing their post-merge review |
| `sla-nudge` | 11:00, 15:00 | MRs past their first-review SLA |

Nothing is posted when there's nothing to report. These are channel posts. The **personal** DMs come from the notifier (below).

## Notification DMs (notify.py)

[`docent-mcp/docent_mcp/notify.py`](../docent-mcp/docent_mcp/notify.py) holds the DM wording (`TEMPLATES`, `digest`, `sla_nudge`),
the reminder slots (`REMINDER_SLOTS`: digest 09:00, SLA checks 11:00 and 15:00), the comment throttle (`THROTTLE`: 15 minutes)
and outbox retention (`KEEP`: 90 days). See [features.md](features.md#-personal-dms) for exactly what's sent when.
