@AGENTS.md

## Claude Code

- The API tests need a Postgres to create databases on. Set `TEST_DATABASE_URL`, or start one with
  `docker compose up -d postgres` and point the variable at it.
- To try a change end to end, run `docker compose up -d --build --wait`, then `pnpm demo` in `api/`.
- `.env` files are not yours to read. Ask the user for a setting instead.
