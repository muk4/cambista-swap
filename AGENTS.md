# cambista-swap

Public demo that swaps crypto between Ethereum, Solana and Bitcoin on test networks. No accounts, no real money.

- `backend/` - Python 3.13, FastAPI.
- `frontend/` - Angular 21, PrimeNG 21.
- `tests/` - one set of scenarios, run fast (in-memory networks) or full (local networks).
- `docs/spec/` - `test-scenarios.md` lists the numbered scenarios that issues refer to, `prd.md` says what must work, `architecture.md` says how it is built, `user-stories.md` is the source of the issues, `screens/` shows every screen.

`npm run check` runs every gate for both languages, `npm run format` fixes formatting, `npm run test:full` runs the full scenarios. They exist once the repository skeleton (T-02) is done.

## Rules

- When starting a session or a worktree, run `git fetch origin` and, before any work, fast-forward the current branch to its upstream, if it has one, and then to `origin/main`, unless the user names another version or says not to update. If either cannot fast-forward, say so.
- Before opening a pull request, review the change as `REVIEW.md` says.
- Never make checks pass by weakening tests or lint rules.
- The money rules in `docs/spec/architecture.md` ("Sending money") outrank everything else. When code and a rule disagree, the code is wrong.
- The repo is public. Never commit keys, seeds, tokens, passwords, private addresses or paths. Keys come only from environment variables. Only test networks are allowed.

## Code

- No comments, apart from tool directives with a reason.
- No en or em dashes, only the plain hyphen.
- Build only what the task asks for.
- Do not silence the type checkers. Amounts are `Decimal`, never `float`.
- A file is one concept. No `utils`, `helpers` or `common`.
- Limits, times and thresholds live in the configuration, not in the code.
- Every user-visible text exists in Polish and English, with English as the fallback. English wording comes from the PRD, Polish from the screens.
- Code, issues, pull requests, commits and documentation are in English.
