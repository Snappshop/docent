# ☸️ Deploying on Kubernetes

The Helm chart in [`charts/docent`](../charts/docent) deploys the following. Names assume the release is called
`docent`, as in every command below. Any other release name gets a `<release>-docent` prefix.

| Resource | What |
|---|---|
| Deployment `docent` | The agent (container `agent`, Hermes Agent) and the notifier sidecar (container `notifier`). Exactly one replica. |
| Deployment + Service `docent-mcp` | docent-mcp on port 8765, the only workload with the GitLab token |
| PersistentVolumeClaim `docent` | Agent sessions, logs and the audit trail. Kept on `helm uninstall`. |
| 2 × NetworkPolicy | Optional but strongly recommended (see [security.md](security.md)) |

- [1. Build and push the images](#1-build-and-push-the-images)
- [2. Prepare Postgres](#2-prepare-postgres)
- [3. Write your values](#3-write-your-values)
- [4. Install](#4-install)
- [5. Lock down the network](#5-lock-down-the-network)
- [Operating it](#operating-it)
- [Upgrading Hermes](#upgrading-hermes)

## 1. Build and push the images

You need two images: **docent** (the agent: the upstream Hermes Agent image with this repo's config baked in) and
**docent-mcp** (which also runs the notifier).

**Option A: GitHub Actions.** Push a tag like `v0.1.0`. The [release workflow](../.github/workflows/release.yml)
publishes `ghcr.io/<owner>/<repo>:0.1.0` (agent) and `ghcr.io/<owner>/<repo>-mcp:0.1.0` (docent-mcp), e.g.
`ghcr.io/<owner>/docent` and `ghcr.io/<owner>/docent-mcp`. Set `image.repository` and `mcp.image.repository` to these.

**Option B: by hand.**

```sh
make docker-build docker-push \
  IMAGE_TAG=0.1.0 \
  AGENT_IMAGE_REPOSITORY=registry.example.com/docent/docent \
  MCP_IMAGE_REPOSITORY=registry.example.com/docent/docent-mcp
```

If your cluster can't pull from Docker Hub, mirror the base image and pass `HERMES_BASE_IMAGE=<your mirror>/hermes-agent:v2026.9.24`.

## 2. Prepare Postgres

The notifier needs a small Postgres database for its poll cursor and DM outbox. It creates its tables on start.
Any Postgres 12+ works, including a managed one, and so does pgbouncer in transaction pooling mode.

```sql
CREATE USER review_notifier WITH PASSWORD '...';
CREATE DATABASE review_notifier OWNER review_notifier;
```

Don't want DMs? Set `notifications.enabled: false` and skip this step. The agent doesn't need Postgres.

## 3. Write your values

```sh
cp examples/values-example.yaml my-values.yaml      # non-secret: safe to commit to your own config repo
cp examples/secrets-example.yaml secrets.yaml       # credentials: git-ignored
```

Edit both. At minimum:

- `image.*` and `mcp.image.*`: the images from step 1
- `chat.platform` (`mattermost`, `telegram` or `bale`), and `mattermost.url` if you use Mattermost
- `mcp.gitlabUrl`, `llm.baseUrl`, `llm.model`
- `access.users`: who may use it ([details](configuration.md#access-who-may-use-it))
- `schedule.timezone` and `schedule.workdays`
- every credential in `secrets.yaml`, with the bot token for your platform (`MATTERMOST_TOKEN`, `TELEGRAM_BOT_TOKEN` or `BALE_BOT_TOKEN`)

Rather not keep credentials in a values file? Create a Secret and reference it:

```sh
kubectl -n docent create secret generic docent \
  --from-literal=gitlab-token=... --from-literal=chat-token=... --from-literal=llm-api-key=... \
  --from-literal=docent-mcp-token="$(openssl rand -hex 32)" --from-literal=database-url=postgresql://...
```

```yaml
env:
  GITLAB_TOKEN: {valueFrom: {secretKeyRef: {name: docent, key: gitlab-token}}}
  MATTERMOST_TOKEN: {valueFrom: {secretKeyRef: {name: docent, key: chat-token}}}   # or TELEGRAM_BOT_TOKEN / BALE_BOT_TOKEN
  LLM_API_KEY: {valueFrom: {secretKeyRef: {name: docent, key: llm-api-key}}}
  DOCENT_MCP_TOKEN: {valueFrom: {secretKeyRef: {name: docent, key: docent-mcp-token}}}
  DATABASE_URL: {valueFrom: {secretKeyRef: {name: docent, key: database-url}}}
```

## 4. Install

```sh
helm upgrade --install docent charts/docent \
  -n docent --create-namespace \
  -f my-values.yaml -f secrets.yaml
```

Watch it come up:

```sh
kubectl -n docent get pods
kubectl -n docent logs deploy/docent -c agent -f
kubectl -n docent logs deploy/docent -c notifier -f
kubectl -n docent logs deploy/docent-mcp -f     # audit log
```

## 5. Lock down the network

Network policies are **off by default**, so a first install works on any cluster. Turn them on for production.
Your CNI must enforce them (Calico and Cilium do; some defaults don't).

```sh
dig +short api.openai.com mattermost.example.com gitlab.example.com   # Bale: tapi.bale.ai
# Telegram: use its published ranges, https://core.telegram.org/resources/cidr.txt
```

```yaml
networkPolicy:
  enabled: true
  dns:                       # your cluster DNS pods
    namespace: kube-system
    podLabels: {k8s-app: kube-dns}
  agentEgressCIDRs:         # LLM endpoint + chat platform
    - 203.0.113.10/32
    - 203.0.113.20/32
  mcpEgressCIDRs:      # GitLab
    - 198.51.100.5/32
  postgres:
    port: 5432
    to:
      - ipBlock: {cidr: 10.0.0.5/32}
```

Then [verify](security.md#verifying-the-network-policies) that the agent pod can't reach GitLab.

> If a hostname resolves to several IPs and you only want to allow one, pin it with
> `agent.hostAliases: [{ip: 203.0.113.10, hostnames: [mattermost.example.com]}]`.
> Cloud LLM APIs often sit behind changing CDN IPs. If so, use an egress proxy or a self-hosted gateway with a stable IP.

## Operating it

| Task | How |
|---|---|
| Change who has access | Edit `access.users`, then `helm upgrade`. Pods restart and re-resolve usernames. |
| Change rules, persona or schedules | Edit the code, build new images, then `helm upgrade` with the new tag |
| Someone renamed in Mattermost | `kubectl rollout restart deploy/docent` |
| Find a Telegram/Bale user's ID | Ask them to message the bot, then `kubectl -n docent logs deploy/docent -c agent \| grep -i "unauthorized user"` |
| See what DMs were sent | Query `docent_notifications` ([features.md](features.md#-notifier-internals)) |
| Turn off the AI summary in DMs | `notifications.summary.enabled: false` |
| Uninstall | `helm uninstall docent`. The PVC is kept: delete it by hand if you want the history gone. |

The agent Deployment uses the `Recreate` strategy with one replica on a ReadWriteOnce volume. A second gateway
on the same bot would answer every message twice.

## Upgrading Hermes

Hermes Agent is pinned to `v2026.9.24` in the [`Dockerfile`](../Dockerfile), [`docker-compose.yml`](../docker-compose.yml)
and [`Chart.yaml`](../charts/docent/Chart.yaml) (`appVersion`). To upgrade:

1. Read the Hermes release notes for config changes, especially new toolsets. Anything new should be added to
   `disabled_toolsets` in [`agent/config.yaml`](../agent/config.yaml) unless you want it.
2. Bump the version in all three places.
3. Test with Docker Compose before rolling out.

`mcp` is pinned in [`docent-mcp/pyproject.toml`](../docent-mcp/pyproject.toml). Bump it deliberately too.
