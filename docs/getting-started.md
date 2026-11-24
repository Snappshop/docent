# 🚀 Getting started

This guide takes you from zero to a working Docent on one machine with Docker Compose, in about 15 minutes.
For production on Kubernetes, do this first to check your tokens, then read [kubernetes.md](kubernetes.md).

- [Prerequisites](#prerequisites)
- [1. Choose a chat platform and create a bot](#1-choose-a-chat-platform-and-create-a-bot)
- [2. Create a read-only GitLab token](#2-create-a-read-only-gitlab-token)
- [3. Pick an LLM](#3-pick-an-llm)
- [4. Configure](#4-configure)
- [5. Start it](#5-start-it)
- [6. Try it](#6-try-it)
- [Troubleshooting](#troubleshooting)

## Prerequisites

| You need | Notes |
|---|---|
| Docker with Compose v2 | `docker compose version` should work |
| Hermes Agent | Nothing to install: the agent image is built `FROM docker.io/nousresearch/hermes-agent:v2026.9.24` (~2.7 GB), which Docker pulls on the first `make up`. No Docker Hub access? See [the README](../README.md#-hermes-agent-what-it-is-and-how-you-get-it). |
| `make` and `openssl` | Optional, but the commands below use them |
| A chat platform | **Mattermost**, **Telegram** or **Bale** (one per installation) |
| A GitLab instance | gitlab.com or self-managed, with API access to the projects you want covered |
| An OpenAI-compatible LLM | Any endpoint that serves `/v1/chat/completions` with tool calling |

## 1. Choose a chat platform and create a bot

Docent lives on **one** chat platform per installation, set with `DOCENT_PLATFORM`. To serve two platforms,
run two installations.

| | Mattermost | Telegram | Bale |
|---|---|---|---|
| `DOCENT_PLATFORM` | `mattermost` | `telegram` | `bale` |
| Who people are in `DOCENT_ACCESS` | Username (automatic) | Numeric user ID | Numeric user ID |
| DMs before first contact | ✅ | ❌ Each person must open the bot and press **Start** once | ❌ Same as Telegram |
| Formatting in DMs | Markdown | HTML | Plain text |
| Status | ✅ Tested | ✅ Tested | 🧪 Experimental (see below) |

### Mattermost

1. As a system admin, enable bot accounts: **System Console → Integrations → Bot Accounts → Enable Bot Account Creation**.
2. Create the bot: **Integrations → Bot Accounts → Add Bot Account**.
   - Username: e.g. `docent`
   - Role: **Member**. The bot doesn't need more.
3. Copy the **access token** shown after creation. This is `MATTERMOST_TOKEN`.
4. *(Optional)* If you want the bot to answer @mentions in a channel, or to post the scheduled digest there,
   add it to that channel and copy the **channel ID** (channel name → **View Info**).

### Telegram

1. Talk to [@BotFather](https://t.me/BotFather), send `/newbot` and follow the prompts.
2. Copy the token it gives you. This is `TELEGRAM_BOT_TOKEN`.
3. *(Optional, for groups)* Add the bot to the group. In @BotFather, `/setprivacy` → **Enable** keeps the bot
   from reading messages that don't mention it.
4. Each person will need their **numeric user ID**: see [Finding people's user IDs](#finding-peoples-user-ids-telegram-and-bale).

If you run your own [Bot API server](https://github.com/tdlib/telegram-bot-api), set `TELEGRAM_API_URL` to its address.

### Bale

1. In Bale, talk to **@botfather**, create a bot and copy its token. This is `BALE_BOT_TOKEN`.
2. Each person will need their **numeric Bale user ID**: see [Finding people's user IDs](#finding-peoples-user-ids-telegram-and-bale).

> 🧪 **Bale support is experimental.** Bale's Bot API follows Telegram's, so Docent connects to it through
> the same Telegram adapter, pointed at `https://tapi.bale.ai` (override with `BALE_API_URL`). It's tested
> against a Telegram-compatible mock but not yet against Bale itself. Check two things when you first try it:
> the bot answers, and its replies don't show stray backslashes (a sign Bale ignores Telegram's MarkdownV2
> formatting). DMs from the notifier are always sent as plain text on Bale. Please open an issue with what you find.

## 2. Create a read-only GitLab token

Docent only reads. Give it the least access that works:

- **Scope:** `read_api` only
- **Role:** **Reporter** on every project you'll list in `DOCENT_ACCESS`

The cleanest option is a **group access token**, since it creates a dedicated bot user. A project access token or a personal access token of a service account also works.

> 💡 If you want "your approval was reset" DMs, enable **Settings → Merge requests → Remove all approvals when commits are added** in each project.

## 3. Pick an LLM

Any OpenAI-compatible endpoint works. You need three values:

| Provider | `LLM_BASE_URL` | `LLM_MODEL` (example) |
|---|---|---|
| OpenAI | `https://api.openai.com/v1` | `gpt-4o-mini` |
| Azure OpenAI / LiteLLM / OpenRouter | your proxy's `/v1` URL | your deployment name |
| Self-hosted (vLLM, Ollama, …) | e.g. `http://vllm:8000/v1` | the served model |

The model must support **tool calling**. The DM summaries send `reasoning_effort: low`. If your endpoint rejects that parameter,
set `LLM_REASONING_EFFORT=` (empty).

## 4. Configure

```sh
make env        # copies .env.example to .env and generates DOCENT_MCP_TOKEN
```

Open `.env`, set `DOCENT_PLATFORM`, and fill in that platform's section plus GitLab and the LLM.
The most important setting is **who may use the bot**: a JSON object from each person's name to the GitLab projects
they may ask about, and who they are on your platform:

```sh
# Mattermost: the short form is enough when GitLab and Mattermost usernames match
DOCENT_ACCESS='{"alice": ["my-group/backend", "my-group/frontend"], "@scheduler": ["my-group/backend"]}'

# Telegram (or "bale"): add each person's numeric user ID
DOCENT_ACCESS='{"alice": {"telegram": 123456789, "projects": ["my-group/backend"]}, "@scheduler": ["my-group/backend"]}'
```

The full form of an entry, using only the keys you need:

```json
"bob": {"gitlab": "bsmith", "mattermost": "bob.smith", "telegram": 123456789, "bale": 987654321,
        "projects": ["my-group/backend"]}
```

- The key (`"bob"`) is the person's name in Docent. It's also their GitLab and Mattermost username unless `gitlab` / `mattermost` say otherwise.
- Nobody else can talk to the bot or get DMs. People without an ID for the active platform are skipped (and logged).
- `@scheduler` lists the projects covered by the scheduled **channel** posts (only used if `DOCENT_HOME_CHAT` is set).
- Keep the JSON on one line, inside single quotes.

Set your working calendar too, since SLAs count working hours only:

```sh
DOCENT_TIMEZONE=Europe/Berlin
DOCENT_WORKDAYS=mon,tue,wed,thu,fri
```

All settings: [configuration.md](configuration.md).

### Finding people's user IDs (Telegram and Bale)

Bots can't look people up by username, so Docent needs each person's numeric user ID. The easiest way:

1. Start Docent (next step). Ask each person to open the bot and send it any message, e.g. press **Start**.
2. They get no reply yet (unknown senders are ignored on purpose), but their ID is logged:
   ```sh
   docker compose logs agent | grep -i "unauthorized user"
   # [Telegram] Blocked unauthorized user 123456789 in chat 123456789
   ```
3. Add the ID to their entry in `DOCENT_ACCESS` and restart: `docker compose up -d agent notifier docent-mcp`.

This also takes care of the **Start** step: Telegram and Bale bots can only DM people who have opened them once.
(On Telegram, bots such as @userinfobot also show your ID.) Bale logs say `[Telegram]` too, since Bale runs
through the same adapter.

## 5. Start it

```sh
make up      # = docker compose up --build -d
make logs    # = docker compose logs -f
```

The first build pulls the upstream Hermes Agent image (`nousresearch/hermes-agent`, about 2.7 GB), so give it a few minutes.
If the pull fails (`pull access denied`, `toomanyrequests`, timeouts), run `docker pull docker.io/nousresearch/hermes-agent:v2026.9.24`
to see the error, or set `HERMES_IMAGE=<your mirror>/hermes-agent:v2026.9.24` in `.env`.
When everything is healthy you'll see:

- `docent-mcp`: `Uvicorn running on http://0.0.0.0:8765`
- `notifier`: `{"msg": "started", "platform": "telegram", …}`, then a log line per DM it sends
- `agent`: `[docent] platform: …`, then the Hermes gateway connecting to your platform

Check the status any time with `docker compose ps`.

## 6. Try it

Open a DM with the bot and try:

| Say | What happens |
|---|---|
| `what can I ask about?` | Lists your projects |
| `my reviews` | MRs waiting for you, with waiting time, SLA and estimated minutes |
| `summarize my-group/backend!42` | 30-second summary: what it does, where to start, where the risk is |
| `does !42 touch migrations?` | Answers from the diff |
| `/new` | Starts a fresh conversation |

Then request someone's review on an MR in a covered project. Within about a minute, they get a DM.
To test DMs about **your own** actions (e.g. adding yourself as reviewer), set `NOTIFY_SELF_USERS=<your name>`.

## Troubleshooting

| Symptom | Check |
|---|---|
| `agent` exits with `nobody in access.users can use Docent on …` | On Mattermost: the usernames don't exist, or `MATTERMOST_TOKEN` / `MATTERMOST_URL` are wrong. On Telegram/Bale: nobody has a numeric ID for that platform in `DOCENT_ACCESS`. |
| Log says `skipped (…): …` | Those people are misspelled or deactivated (Mattermost), or have no ID for this platform (Telegram/Bale). Everyone else still works. |
| `agent` exits with `DOCENT_PLATFORM must be …` or `parameter not set` | Set `DOCENT_PLATFORM` and that platform's token (`MATTERMOST_*`, `TELEGRAM_BOT_TOKEN` or `BALE_BOT_TOKEN`). |
| `docent-mcp` exits with `DOCENT_MCP_TOKEN must be set (32+ chars)` | Run `make token` and put the result in `.env`. |
| `docent-mcp` exits with `DOCENT_ACCESS grants no projects` | `DOCENT_ACCESS` is empty or isn't valid JSON. Keep the single quotes around it. |
| The bot doesn't answer | DM it directly (group chats need `DOCENT_ALLOWED_CHATS` and an @mention). Make sure you're in `DOCENT_ACCESS` with the right ID. Unknown senders are ignored silently, on purpose: look for `unauthorized user` in `docker compose logs agent`. |
| Telegram/Bale DMs fail with `403` / `bot can't initiate conversation` | That person hasn't opened the bot and pressed **Start** yet. |
| "project … is not available to you" | That project isn't listed for you in `DOCENT_ACCESS`. |
| GitLab `401` / `403` / `404` in the logs | The token is missing `read_api`, or doesn't have Reporter access on that project. |
| DMs aren't arriving | `docker compose logs notifier`. Look for `dm failed` or `poll failed`. On first start it only picks up events from that moment on, with no backlog. |
| DMs arrive without the 🤖 summary | `docker compose logs notifier \| grep "summary failed"`. Often fixed with `LLM_REASONING_EFFORT=`. |
| Digest arrives at the wrong time | Set `DOCENT_TIMEZONE` and `DOCENT_WORKDAYS`. |

See what the notifier sent, and why something failed:

```sh
docker compose exec postgres psql -U docent -c \
  "select recipient, kind, ref, sent_at, attempts, last_error from docent_notifications order by created_at desc limit 20;"
```

Start over completely (deletes the conversation history and the notifier state):

```sh
docker compose down -v
```
