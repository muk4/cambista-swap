# cambista-swap

Public demo that swaps crypto between Ethereum, Solana and Bitcoin on test networks. No accounts, no real money.

- `backend/` - Python 3.13, FastAPI. Modules and their boundaries are in `docs/spec/architecture.md`.
- `frontend/` - Angular 21, PrimeNG 21.
- `tests/` - one set of scenarios, run fast (in-memory networks) or full (local networks).
- `docs/spec/` - `prd.md` says what must work, `architecture.md` says how it is built, `user-stories.md` is the source of the issues.
- `docs/test-scenarios.md` - the numbered scenarios that issues refer to.
- `docs/spec/screens/` - every screen as an image. Build the screens with Angular and PrimeNG components.

`npm run check` at the repo root runs every gate for both languages. `npm run format` fixes formatting. `npm run test:full` runs the full scenarios.

## Task loop

Work through the issues without asking the user, one at a time.

1. Take the lowest-numbered open issue labelled `ready-for-agent` whose blockers are all closed. A cleanup issue goes before any other new issue.
2. Start a fresh session from an up-to-date `main`, on the branch `issue-<number>`.
3. Read the issue, the PRD requirements, screens and test scenarios it names, and the architecture sections it touches.
4. Write the code together with its tests. Every named scenario needs a test.
5. Run `npm run check` until it passes, then open a pull request.
6. Run the review from `REVIEW.md`, fix the findings that are right, run the gates again.
7. Run the review a second time. When it is clean and CI is green, merge the pull request, close the issue and go back to step 1.
8. When the second round still has findings that are right, do not start a third one. Label the issue `ready-for-human`, post the numbered findings, leave the pull request open and go back to step 1.
9. When every remaining issue is blocked or waits for a human, stop and report which ones and why.

Label an issue `ready-for-human` as soon as it needs an account, a key, test coins or a physical phone.

## Gates are not negotiable

- Never raise a limit, switch off a rule, or skip, delete or weaken a test to make a task pass.
- A suppression is allowed only when nothing else works, with a short reason, for one statement. The review checks every new one.
- The money rules in `docs/spec/architecture.md` ("Sending money") outrank everything else. When code and a rule disagree, the code is wrong.

## Public repo

The repo is public. Before every push, check that the commit contains no keys, seeds, tokens, passwords, private addresses or paths. If anything looks problematic, do not push; label the issue `ready-for-human`.

Keys come only from environment variables. Only test networks are allowed.

## Rules for code

### No comments

Do not write comments in code or config files. Code and naming must explain themselves: if something needs a comment to be understandable, change the name or the structure instead.

Exception: tool directives with a reason, such as `// biome-ignore lint/...: reason` or `# noqa: RULE` with the reason in the pull request.

### No en or em dashes

Do not use the en dash (U+2013) or em dash (U+2014) anywhere. Use a plain hyphen (-).

### Naming

- Booleans: is/has/can/should prefix, positive names.
- Numbers say what they measure: `depositAmount`, `retryCount`, `feeRate`. Put the unit in the suffix only when it is unclear.
- Amounts always say the asset or the currency when more than one is in scope.
- Single letters only for coordinates, loop indexes and parameters of one-line lambdas.
- No abbreviations except `id`, `tx`, `db`, `api`, `url`.
- Collections in plural, maps as `valueByKey`.
- Names from the architecture ("Names") are used as they are in the database, the API and the frontend.
- TypeScript uses camelCase, Python uses snake_case.

### Functions

- One function, one job, within the linter limits.
- If you want a section header inside a function, extract a function whose name says the same thing.
- No nested ternaries: use early `return`.

### Types

- TypeScript: no `any`, `as unknown as` or `as X` to silence the compiler. Write a type guard instead.
- Python: no `Any`, `cast` or `type: ignore` to silence Pyright. Amounts are `Decimal`, never `float`.
- No tuples or loose dictionaries as data structures: use an object, a dataclass or a Pydantic model with named fields.
- No defensive checks for what types already guarantee, and no `try` that only logs or rethrows.

### No duplication or dead code

- Before writing a helper, check the existing modules.
- An expression repeated in three places becomes a function.
- Remove unused exports, parameters and branches; do not keep them just in case.
- Build only what the issue asks for. No hooks, options or layers for later.

### Modules

- A file is one concept: a module together with its types and helpers.
- Export only what another file uses.
- Functions over stateless classes. A class only when it has state and a lifecycle, or when the framework needs one.
- No junk-drawer files (`utils`, `helpers`, `misc`, `common`): the file name says which concept it holds.
- Do not extract part of a function into a separate file just to make it shorter.
- Python: `domain` imports nothing from the project, `services` never names a concrete network, `api` and `workers` only call `services`.
- Angular: use `inject()`, never constructor injection. Standalone components, signals, `OnPush`. Named exports and no barrel files.

### Numbers and text

- Limits, times and thresholds live in the configuration under a name, never in the code.
- Every user-visible text exists in Polish and English. English is the fallback. English wording comes from `docs/spec/prd.md`, Polish wording from the screens.

## Writing

- Issues, pull requests, commits, reviews and all repository documentation are in English.
- Include only what the diff, tests or issue cannot show. Pull request in 1-3 sentences.
