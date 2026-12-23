# Code review

Every pull request is reviewed by one subagent that has not seen the code being written. It checks:

- Does the diff do what the issue asks, no less and no more?
- Does it follow AGENTS.md? Skip what tooling already checks.
- Does code that sends money keep every rule in docs/spec/architecture.md, "Sending money"?
- Would each test fail if the behaviour broke? Does every scenario named in the issue have a test?
- Could this be simpler?
- Is a limit raised, a rule suppressed or a test removed without a reason?

Report only findings with proof: a file and line, a quoted requirement or a failing test. No findings is a good result.

Fix the findings that are right, then review once more. There is no third round, see AGENTS.md.
