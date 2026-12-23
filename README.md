<div align="center">

# 🏛️ Docent

**Your merge requests, explained.**<br/>
A friendly, read-only code review guide for GitLab, living in **Mattermost**, **Telegram** or **Bale**.

It tells people when a review is waiting for them, summarizes merge requests in 30 seconds,
answers questions about them, and nudges gently when a review passes its SLA.
It never approves, merges, labels or comments.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![Helm chart](https://img.shields.io/badge/helm-chart-0F1689)
![MCP](https://img.shields.io/badge/MCP-read--only-6E56CF)
![Chat](https://img.shields.io/badge/chat-Mattermost%20%7C%20Telegram%20%7C%20Bale-2CA5E0)

[Quick start](#-quick-start) ·
[Features](docs/features.md) ·
[Configuration](docs/configuration.md) ·
[Kubernetes](docs/kubernetes.md) ·
[Security model](docs/security.md)

</div>

---

> **Why "Docent"?** A museum docent guides you through the collection, explains what you're looking at and
> points out what matters, but never touches the art. Docent does the same for your code reviews: it reads,
> explains and reminds, and it's read-only by design.

## 💬 Chat platforms

Docent runs on one chat platform per installation:

| Platform | Status | Notes |
|---|---|---|
| **Mattermost** | ✅ Stable | People are matched by username |
| **Telegram** | ✅ Supported | People are matched by numeric user ID; each person presses **Start** once |
| **Bale** | 🧪 Experimental | Uses Bale's Telegram-compatible Bot API; not yet tested against Bale itself ([details](docs/getting-started.md#bale)) |

## ✨ What it does

| | |
|---|---|
| 👀 **Instant review DMs** | About a minute after someone requests your review or assigns you an MR, you get a DM with a 🤖 2–3 sentence AI summary, the size, estimated review time, pipeline status, SLA deadline and a lane warning (e.g. *"touches migrations → maybe `lane::sensitive`?"*). |
| ✅ **Approvals, comments & resets** | One-line DMs when your MR is approved, commented on, a thread is resolved, or a push resets your approval. Comment text is never copied into chat, and the DMs are rate-limited. |
| ☀️ **Morning digest** | One DM each workday at 09:00 listing what's waiting for you, oldest first, with waiting time, SLA status and estimated minutes. Nothing is sent when nothing is waiting. |
| ⏰ **SLA nudges** | One friendly nudge per MR when it passes its first-review SLA, counted in *working hours*. |
| 💬 **Ask the MR** | DM the bot: *"my reviews"*, *"summarize group/repo!42"*, *"does !42 touch the payment flow?"*, *"what did reviewers say?"*, *"rewrite this comment kindly: …"* |
| 🚑 **Hotfix follow-up** | Reminds the team about merged hotfixes that still need their post-merge review. |

**Every number is computed in plain, tested Python** ([`policy.py`](docent-mcp/docent_mcp/policy.py)), never by the LLM. The model only words the results.

## 🧭 How it works

```mermaid
flowchart LR
    MM["💬 Mattermost / Telegram / Bale"]
    subgraph agent_pod["agent pod"]
        H["🏛️ agent<br/>Hermes Agent, Docent tools only"]
        N["🔔 Notifier sidecar<br/>(plain code)"]
    end
    subgraph mcp_pod["docent-mcp pod"]
        R["🛠️ docent-mcp<br/>read-only MCP tools"]
    end
    GL[("🦊 GitLab")]
    LLM["🧠 LLM<br/>(OpenAI-compatible)"]
    PG[("🐘 Postgres<br/>cursor + DM outbox")]

    MM <--> H
    H -- "MCP + bearer token<br/>+ signed caller" --> R
    N -- "/events, /waiting" --> R
    R -- "GET only" --> GL
    H --> LLM
    N -. "optional summary" .-> LLM
    N --> MM
    N --> PG
```

| Component | Role |
|---|---|
| **agent** | [Hermes Agent](https://github.com/NousResearch/hermes-agent) with Docent's config baked in. The chat gateway: talks to people on your chat platform and runs the scheduled channel posts. Every tool except Docent's review tools is disabled. |
| **docent-mcp** | A small MCP server and the **only** holder of the GitLab token. It only sends `GET` requests, only to your GitLab, and only for allowed projects. Each person sees only their own projects. |
| **Notifier** | A sidecar that polls docent-mcp every minute and sends personal DMs from fixed templates. It doesn't use the LLM, except for the optional 2–3 sentence summary. Its state lives in Postgres. |
| **docent-identity plugin** | Stamps the real chat sender, HMAC-signed, on every tool call, so a prompt like *"pretend I'm alice"* can't change who is asking. |

## 🤖 Hermes Agent: what it is and how you get it

Docent's chat assistant runs on **[Hermes Agent](https://github.com/NousResearch/hermes-agent)**, an open-source
agent framework by Nous Research. It provides the chat gateway (Mattermost / Telegram), the tool-calling loop,
MCP support, plugins and cron jobs. Docent adds the review tools, the persona and the lockdown on top.

**You don't install or set up Hermes yourself.** The agent image is built *from* the official Hermes Docker
image, so Docker downloads it for you:

```dockerfile
# Dockerfile
ARG HERMES_IMAGE=docker.io/nousresearch/hermes-agent:v2026.9.24
FROM ${HERMES_IMAGE}
```

- **Getting it:** `make up` (or `make docker-build`) pulls `nousresearch/hermes-agent:v2026.9.24` from Docker Hub
  on the first build. It's about **2.7 GB**, so the first build takes a few minutes. To fetch it ahead of time:
  `docker pull docker.io/nousresearch/hermes-agent:v2026.9.24`
- **Configuring it:** nothing to do. Don't run `hermes setup` or edit files inside the container: Docent's
  [`agent/config.yaml`](agent/config.yaml), [`SOUL.md`](agent/SOUL.md) and plugin are copied into the image and
  re-applied on every start. Your LLM endpoint, key and chat bot token go in `.env` (or Helm values), and the
  [entrypoint](agent/entrypoint.sh) passes them to Hermes.
- **No Docker Hub access?** (air-gapped network, rate limits, a registry mirror) Push the image to your own registry and
  point the build at it: `HERMES_IMAGE=<mirror>/hermes-agent:v2026.9.24` in `.env` for Compose, or
  `make docker-build HERMES_BASE_IMAGE=<mirror>/hermes-agent:v2026.9.24`.
- **Version:** Hermes is pinned on purpose, because Docent's lockdown depends on its config format. To upgrade, see
  [Upgrading Hermes](docs/kubernetes.md#upgrading-hermes).

## 🚀 Quick start

Run the whole stack on one machine with Docker Compose. You need:

- 🐳 **Docker** with Compose v2, plus ~4 GB of disk and access to Docker Hub for the [Hermes Agent base image](#-hermes-agent-what-it-is-and-how-you-get-it)
- 💬 A bot on **Mattermost**, **Telegram** or **Bale** ([how](docs/getting-started.md#1-choose-a-chat-platform-and-create-a-bot))
- 🦊 A **GitLab** token with `read_api` scope and Reporter access ([how](docs/getting-started.md#2-create-a-read-only-gitlab-token))
- 🧠 An **OpenAI-compatible** LLM endpoint and key (OpenAI, Azure OpenAI, vLLM, Ollama, LiteLLM, …)

```sh
git clone <this-repo-url> docent
cd docent

make env        # creates .env with a fresh random DOCENT_MCP_TOKEN
$EDITOR .env    # pick DOCENT_PLATFORM, then fill in its bot token, GitLab, the LLM, and who gets access

make up         # builds and starts postgres, docent-mcp, notifier and agent
make logs       # watch it start
```

Then send the bot a DM: **"what can I ask about?"** or **"my reviews"** 🎉

👉 Step by step, with troubleshooting: **[docs/getting-started.md](docs/getting-started.md)**

## ☸️ Production: Kubernetes

The Helm chart in [`charts/docent`](charts/docent) runs the agent and docent-mcp in **separate pods**. Each pod gets its own NetworkPolicy and its own secrets, and runs non-root with a read-only root filesystem and no capabilities.

```sh
helm upgrade --install docent charts/docent \
  -n docent --create-namespace \
  -f my-values.yaml -f secrets.yaml
```

👉 **[docs/kubernetes.md](docs/kubernetes.md)**: building images, values, network policies, Postgres, upgrades.

## 🔐 Security at a glance

Each layer assumes the one above it has failed. See **[docs/security.md](docs/security.md)** for the full model.

- **Read-only by construction.** No write tools exist. The GitLab client only sends `GET`, to one host, without following redirects.
- **Least privilege.** Only docent-mcp holds the GitLab token. The agent never sees it, and docent-mcp never sees the chat or LLM tokens.
- **Per-person scope.** Each person can only ask about the projects listed for them. Every call is signed, and the model can't choose who it is.
- **Closed by default.** Unknown senders get no reply. Channels are off unless you allow them. Slash commands that could re-enable tools are locked.
- **Prompt-injection aware.** MR titles, descriptions, diffs and comments are marked as untrusted data everywhere.
- **Audited.** One JSON log line per tool call, plus every conversation in Hermes' `state.db`.

## ⚙️ Configuration

| What | Where |
|---|---|
| Who may use it, and which projects each person sees | `access.users` (Helm) / `DOCENT_ACCESS` (Compose) |
| Chat platform | `chat.platform` / `DOCENT_PLATFORM`: `mattermost`, `telegram` or `bale` |
| GitLab, chat and LLM endpoints | `mcp.gitlabUrl`, `mattermost.url`, `telegram.apiUrl`, `bale.apiUrl`, `llm.*` |
| Timezone, workdays, working hours | `schedule.*` / `DOCENT_TIMEZONE`, `DOCENT_WORKDAYS`, … |
| Lanes, SLA hours, sensitive paths, review-time estimate | [`docent-mcp/docent_mcp/policy.py`](docent-mcp/docent_mcp/policy.py) |
| Persona, tone, hard rules | [`agent/SOUL.md`](agent/SOUL.md) |
| Scheduled channel posts | [`agent/jobs.sh`](agent/jobs.sh) |
| DM wording | `TEMPLATES` in [`docent-mcp/docent_mcp/notify.py`](docent-mcp/docent_mcp/notify.py) |

👉 Full reference: **[docs/configuration.md](docs/configuration.md)**

## 📁 Repository layout

```text
.
├── agent/                      # Everything baked into the agent image (Hermes Agent)
│   ├── config.yaml             #   model, toolsets (review only), chat lockdown
│   ├── SOUL.md                 #   persona and hard rules
│   ├── jobs.sh                 #   scheduled channel posts (digest, SLA, hotfix)
│   ├── entrypoint.sh           #   rebuilds config from the image on every start
│   └── plugins/docent-identity #   signs the real sender onto every tool call
├── docent-mcp/                 # Read-only GitLab MCP server + notifier (Python)
│   ├── docent_mcp/policy.py    #   ⭐ the rules: lanes, SLAs, working hours, estimates
│   ├── docent_mcp/server.py    #   MCP tools, /events and /waiting, auth guard, audit log
│   ├── docent_mcp/notify.py    #   DM notifier: templates, digest, nudges, outbox
│   ├── docent_mcp/gitlab.py    #   GET-only GitLab client with a project fence
│   └── tests/                  #   self-checks (no network needed)
├── charts/docent/              # Helm chart
├── examples/                   # Example Helm values and secrets
├── docs/                       # Guides
├── docker-compose.yml          # Local stack
└── Dockerfile                  # Agent image
```

## 🧑‍💻 Development

```sh
make test     # rules, GitLab fence, auth guard, notifier templates (no network needed)
make lint     # helm lint + template
make help     # all targets
```

The notifier's Postgres tests (throttling, cursor safety, transaction boundaries) need Postgres:
`TEST_DATABASE_URL=postgresql://… make test`. CI runs them against a Postgres service and fails if they are skipped.

Contributions are welcome! Please read **[CONTRIBUTING.md](CONTRIBUTING.md)**. To report a vulnerability, see **[SECURITY.md](SECURITY.md)**.

## 🙏 Acknowledgements

Built on **[Hermes Agent](https://github.com/NousResearch/hermes-agent)** by Nous Research and the **[Model Context Protocol](https://modelcontextprotocol.io)**.

## 📄 License

[MIT](LICENSE)
