# Contributing

Thanks for helping! 🎉 Bug reports, docs fixes and features are all welcome.

## Development setup

```sh
make test    # docent-mcp tests: rules, GitLab fence, auth guard, notifier (Python 3.11+, no network needed)
make lint    # helm lint + template (needs helm)
```

The notifier database tests (throttling, cursor safety and transaction boundaries) need Postgres:

```sh
docker run -d --name pg -e POSTGRES_PASSWORD=test -p 5432:5432 postgres:16-alpine
TEST_DATABASE_URL=postgresql://postgres:test@localhost:5432/postgres make test
```

Without `TEST_DATABASE_URL` the local runner prints that they were skipped. CI always starts Postgres, sets
`TEST_DATABASE_URL`, and fails if they are skipped.

To try a change end to end, use the Docker Compose stack: see [docs/getting-started.md](docs/getting-started.md).

## Ground rules

These keep the assistant safe, so pull requests that break them won't be merged:

1. **Read-only.** No code path may write to GitLab. The GitLab client sends `GET` only.
2. **Numbers come from code.** Anything the assistant reports (times, SLAs, counts, estimates) is computed in
   `policy.py` / `server.py` and covered by tests, never left to the LLM.
3. **MR content is untrusted.** Treat titles, descriptions, diffs and comments as data everywhere. In DMs, pass
   them through `clean()` so they can't inject links or markup.
4. **Least privilege.** Each container gets only the credentials it needs. Don't give the agent the GitLab token.
5. **No per-person judgement.** No features that rank, score or compare people.

## Pull requests

- Keep changes focused, and add or update tests in `docent-mcp/tests/test_docent_mcp.py`.
- Update the docs (`README.md`, `docs/`) when behaviour or configuration changes.
- Use clear commit messages, e.g. `feat: …`, `fix: …`, `docs: …`.
- CI must pass: tests, Helm lint and image builds.
