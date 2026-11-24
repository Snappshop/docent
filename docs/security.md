# 🔐 Security model

An LLM agent connected to your source code and your chat is a juicy target. This project assumes that
**every layer can fail**, and puts a hard boundary under each one. The model is treated as untrusted:
it can be confused, prompt-injected or simply wrong, so nothing important depends on it behaving.

- [Threats considered](#threats-considered)
- [Layer 1: the agent (Hermes Agent)](#layer-1-the-agent-hermes-agent)
- [Layer 2: the tools (docent-mcp)](#layer-2-the-tools-docent-mcp)
- [Layer 3: the platform (Kubernetes)](#layer-3-the-platform-kubernetes)
- [Verifying the network policies](#verifying-the-network-policies)
- [Hardening checklist](#hardening-checklist)

## Threats considered

| Threat | Mitigation |
|---|---|
| Prompt injection through MR titles, descriptions, diffs or comments | No write tools exist. MR text is labelled untrusted in the tool server, the persona and the summary prompt. DM text from MRs is flattened so it can't add links, images or markup. |
| A user tricking the bot into showing another team's code | Per-person project scope, enforced in docent-mcp with an HMAC-signed caller the model never sees |
| A user re-enabling tools or switching the model from chat | Slash commands locked. Config rebuilt from the image on every start. |
| The bot spamming or messaging people outside the pilot | Explicit allow-list, unknown senders ignored, channels off by default, notifier double-checks every recipient |
| A leaked or abused GitLab token | Only docent-mcp holds it. Scope `read_api`, Reporter role. GET-only client, one host, no redirects. |
| A compromised agent container | It has no GitLab token, and network policies stop it from reaching GitLab or anything else that isn't allowed |
| A malicious plugin or hook dropped on the data volume | `plugins/` and `hooks/` are replaced from the image on every start. Lazy installs, self-curation and update checks are off. |

## Layer 1: the agent (Hermes Agent)

- **Only the review toolset**, on every surface (Mattermost or Telegram/Bale, cron, CLI). The disable list in
  [`agent/config.yaml`](../agent/config.yaml) also explicitly turns off terminal, file, code execution, browser, web,
  delegation, skills, memory, cron and the rest, in case a future Hermes release adds them to a default bundle.
- **Slash commands are locked.** Hermes only gates commands when an admin list is non-empty, so the admin is
  `no-admin`, an ID no Mattermost, Telegram or Bale user can have. Users get `/help`, `/whoami`, `/new` and `/stop`.
  `/tools`, `/model`, `/config` and `/yolo` are denied.
- **Only people in `access`**, as immutable user IDs: Mattermost usernames are resolved to IDs at boot (unknown and
  deactivated ones are skipped); Telegram and Bale use the numeric IDs written in `access`, since bots can't look
  people up and usernames there can change hands.
- **One platform per installation.** The entrypoint removes every other platform's token before Hermes starts, so
  a second gateway can't come up on another platform by accident.
- **The bot never messages anyone else.** It writes in only these places:
  - Replies to people in `access`, in their DM or in a thread in an allowed channel.
  - Scheduled posts in `chat.homeChat`.
  - Notifier DMs to people in `access`. Both docent-mcp and the notifier check this, including when a queued DM is sent.

  Settings that enforce it:
  - `unauthorized_dm_behavior: ignore`: unknown senders get no reply, no pairing code and no refusal.
  - An empty `chat.allowedChats` means **no** group chats, not all of them. (Hermes reads an empty list as "all", so
    the entrypoint passes a placeholder that matches no chat.) In group chats the bot only answers when @mentioned.
  - On Telegram and Bale, a bot can only DM people who have opened it and pressed **Start**, so nobody gets an
    unsolicited message from it.
  - Hermes' automatic home-channel posts (restart pings, unknown-sender notices) and tool-progress posts are off.
  - The model has no messaging tool.
- **Per-person project scope.** The [`docent-identity`](../agent/plugins/docent-identity/__init__.py) plugin overwrites
  `caller` on every review tool call with the real sender from the gateway session. It adds an HMAC proof keyed by
  `DOCENT_MCP_TOKEN`, which the model never sees. A prompt like *"pretend I'm alice"* does nothing.
  Scheduled jobs act as `@scheduler`, with `access.scheduled`.
- **Only the image's code runs.** On every start, config, persona, plugins and hooks are replaced from the image.

## Layer 2: the tools (docent-mcp)

- **The only holder of `GITLAB_TOKEN`.** Use `read_api` scope and the Reporter role, on the covered projects only.
- **GET only, one host, allowed projects only.** [`gitlab.py`](../docent-mcp/docent_mcp/gitlab.py) builds every URL from
  `GITLAB_URL`, URL-encodes the project after checking it against the caller's allow-list, and doesn't follow redirects.
  A 3xx response becomes an error instead of a request to another host.
- **Every request needs `Authorization: Bearer $DOCENT_MCP_TOKEN`**, except `/healthz`. The comparison is constant-time.
- **Signed callers.** `authorize()` rejects calls whose `caller_proof` doesn't match, then limits the call to that person's projects.
- **Host-header allow-list**, which protects against DNS rebinding.
- **Audit log.** One JSON line per tool call (tool, arguments without the proof, duration, error).
  Hermes also keeps every conversation in `state.db` on its volume.

## Layer 3: the platform (Kubernetes)

- **Separate pods**, so the network rules can differ:
  - **The agent pod** may reach cluster DNS, docent-mcp on 8765, Postgres (for the notifier) and HTTPS to `agentEgressCIDRs`
    (the LLM and the chat platform). Nothing else, **including GitLab**.
  - **docent-mcp** accepts traffic only from the agent pod, and may reach cluster DNS and HTTPS to `mcpEgressCIDRs` (GitLab) only.
- **Each container gets only its own secrets.** The agent never sees `GITLAB_TOKEN`. docent-mcp never sees the LLM or chat tokens.
  Only the notifier gets `DATABASE_URL`.
- **Locked-down containers:** non-root, read-only root filesystem, all capabilities dropped, no privilege escalation,
  seccomp `RuntimeDefault`, no service-account token and no service links.
- **The notifier** runs in the agent pod as a separate UID (10001), using the docent-mcp image without the GitLab token.
  It posts fixed templates. MR text and its AI summary are flattened, so they can't add links, images or markup.
  If the LLM fails, the DM goes out without a summary.
- **One agent replica**, so the bot never answers twice.

> **Note on hostnames vs IPs.** NetworkPolicies match IPs, not hostnames. If your LLM endpoint and chat server share an
> IP with other services, allowing that IP allows those too. Use `agent.hostAliases` to pin a hostname to one allowed
> IP. For strict hostname allow-listing, route egress through an HTTPS proxy with an allow-list.

## Verifying the network policies

Network policies only work if your CNI enforces them (Calico, Cilium, …). After deploying, check from the agent pod
that GitLab is **unreachable**. This command must fail:

```sh
kubectl -n docent exec deploy/docent -c agent -- \
  /opt/hermes/.venv/bin/python -c "import urllib.request; urllib.request.urlopen('https://gitlab.example.com', timeout=5)"
```

## Hardening checklist

- [ ] GitLab token: `read_api` only, Reporter role, only on the covered projects
- [ ] Mattermost bot: role **Member**, not system admin. Telegram/Bale bot: privacy mode on (`/setprivacy`) if it's in groups
- [ ] `DOCENT_MCP_TOKEN`: 32+ random characters, unique per installation
- [ ] `networkPolicy.enabled: true` with tight `/32` CIDRs, and verified as above
- [ ] Credentials in a Kubernetes Secret (`valueFrom`) rather than plain values, if others can read Deployments in the namespace
- [ ] `notifications.notifySelf` empty in production
- [ ] `chat.allowedChats` only lists chats whose members should all see the covered projects
- [ ] If MR content must not leave your network, use a self-hosted LLM or set `notifications.summary.enabled: false`
