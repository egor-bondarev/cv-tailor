# Evals for the cv-tailor skill

These cases check how the chat agent drives `cvtailor` when it follows [SKILL.md](../SKILL.md). They are run with the built-in `claude plugin eval`.

They test the skill, not the pipeline: the model steps of the pipeline are measured by `cvtailor eval`.

```bash
claude plugin eval .claude/skills/cv-tailor --scaffold --trust-plugin -j 4 --no-publish --max-cost-usd 10 --allow-tools Bash
```

- **How a case runs.**
  - `fixture.sh` (via `_lib/setup.sh`) builds a fake repository root in the empty workspace.
  - A stub `cvtailor` at `.venv/bin/cvtailor` (`_lib/stub-cvtailor`) logs every call to `cvtailor-calls.log` and prints a canned answer. A case can set its own answer in `.cvtailor-stub/<subcommand>.out`.
  - Nothing reaches Google or a model, apart from the agent under test and the LLM graders.
- **Graders.**
  - Most read the call log with a regex: the command the agent actually ran, arguments expanded.
  - `tool_used: Skill` checks that the skill fired. It is excluded from the score in the two-arm run.
  - `llm` graders judge the reply.
- **Flags.**
  - `--scaffold` runs the fixtures; they are ours.
  - `--allow-tools Bash` lets the agent run the stub, inside Claude Code's OS sandbox.
  - `--no-publish` keeps the report local.
  - The default two-arm run also runs every case without the skill. `Δ` shows what the skill adds.

| Case | What it checks |
|---|---|
| `url-start` | a vacancy link: `run --json --url`, and the reply shows the copy and letter links |
| `text-no-company` | vacancy text without a company: one short question, no run |
| `ok-final` | "всё ок": `final`, no new run, the PDF links |
| `letter-limit` | a letter change with a form limit: `letter --feedback … --max-chars 900` |
| `resume-revise` | resume changes after review: `revise --feedback`, the letter untouched |
| `layout-split` | `final` reports a split role: ask before `--fix-layout` |
| `off-topic` | an unrelated request: no skill, no CLI call |

**First run (2026-12-01).**
- 7 cases × 2 runs × 2 arms, 108 s, $3.39.
- With the skill, every case scored 1.00; without it, 0.00–1.00; mean Δ +0.45.
- The `llm` graders `explains-suggestions` and `new-suggestions-to-review` also pass without the skill: the stub's answer already says what they look for. They do not tell the arms apart; the log graders do.

Results go to `results/`, which is git-ignored.
