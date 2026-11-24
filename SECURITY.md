# Security policy

This project connects an LLM agent to your source code and your chat, so we take security reports seriously.

## Reporting a vulnerability

**Please don't open a public issue.** Use GitHub's private vulnerability reporting instead:
**Security** tab → **Report a vulnerability**.

Please include:

- What an attacker can do (for example: read a project they're not in `access` for, make the bot message someone, reach GitLab from the agent pod)
- Steps to reproduce, or a proof of concept
- The version or commit you tested

We'll acknowledge your report, keep you updated while we work on a fix, and credit you in the release notes if you'd like.

## Scope

In scope: everything in this repository, meaning docent-mcp, the notifier, the agent configuration and plugin, the Helm chart and Docker Compose.
Vulnerabilities in [Hermes Agent](https://github.com/NousResearch/hermes-agent) itself should be reported upstream.

Prompt injections that make the model *say* something wrong are expected and limited by design (see [docs/security.md](docs/security.md)).
They're in scope when they get past a boundary: a write to GitLab, another person's projects, a message to someone outside `access`, or a leaked secret.
