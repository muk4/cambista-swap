# Code review

Run this process in subagents for every pull request, before merging. The reviewers must not have seen the code being written.

## Process

1. Collect the diff with `git diff origin/main...HEAD`, the commits with `git log origin/main..HEAD --oneline`, and untracked files with `git ls-files --others --exclude-standard`.
2. Find the issue from the branch name, then the PRD requirements, screens and test scenarios it names.
3. Run two subagents in parallel with fresh context:
   - Standards: compare the diff with `AGENTS.md` and the smell baseline from `.claude/skills/code-review/SKILL.md`. Skip rules enforced by tooling.
   - Spec: compare the diff with the issue. Report missing or partial requirements, scope creep, and behaviour that is implemented but wrong, quoting the spec line for each finding.
4. Put both reports under `## Standards` and `## Spec` without merging them. Number every finding.
5. Fix the findings that are right. State briefly why any finding is skipped.
6. Run the gates, then the whole review once more. That is the last round: what happens next is in `AGENTS.md`, "Task loop".

## What linters cannot see

Both reviewers look for these first:

- Can this be done with fewer classes, layers or parameters? Name the simpler version.
- Does every name say what the thing does or holds?
- Is there code nobody asked for?
- Does each test check behaviour through a public interface, and would it fail if the behaviour broke? A test that repeats the implementation is a finding.
- Does every test scenario named in the issue have a test?
- Is every new suppression, raised limit or removed test justified? Without a reason it is a hard violation.
- Does code that sends money keep every rule from `docs/spec/architecture.md` ("Sending money")? Check them one by one.

## Proof

A finding needs proof: a failing test, a quoted spec line, or a file and line with the exact problem. Try to disprove it first. No findings is a good result.

## Review text

- English, plain hyphens only.
- Cite file paths and lines. Separate hard violations from judgement calls and state only the missing or wrong behaviour.
- Close with one line: number of findings per axis and the worst one in each.
