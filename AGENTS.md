# cv-tailor: instructions for Codex, Antigravity and other agents

This repository tailors a user's base resume in Google Docs to a job posting and writes a cover letter for it, using only verified facts. The `cvtailor` CLI does the work; you drive it from the chat.

**The procedure lives in one file:** [`.claude/skills/cv-tailor/SKILL.md`](.claude/skills/cv-tailor/SKILL.md). The Claude skill uses the same file. Read it in full before the first `cvtailor` command and follow it step by step. This page only adds what differs for other agents.

Use it when the user:
- pastes a vacancy or a link to one and asks to tailor a resume or write a cover letter;
- asks to change, shorten or fit the letter to a character limit;
- asks to change the tailored resume after reviewing its suggestions;
- asks to continue or finish a run ("проверь", "готово", "ок", "final").

## Notes for every agent

- **Network and files.** `cvtailor` needs network access: Google Docs and Drive, plus the model calls in `cvtailor run`. It also writes to `runs/` and `token.json`. Run its commands with network access, asking for approval when your sandbox blocks it. A read-only sandbox cannot run it.
- **Which model runs the steps.** `cvtailor run` calls the tool set in `config.yaml` under `ai.executor` (default `claude`). If Claude Code is not installed, ask the user to pick the tool they use:
  - `ai.executor: codex` for Codex;
  - `ai.executor: antigravity` for the Antigravity CLI (`agy`).

  Do not edit `config.yaml` yourself.
- **Reviewer.** The second reviewer is `second_reviewer`; `auto` uses Codex if it is installed. When the same family writes and reviews, the summary warns about it; that is expected.
- **Long commands.** One `run` call may take several minutes: give each command up to 600 seconds.
- **Manual mode** (`cvtailor next`, SKILL.md section 4) is for when no scripted model call works. Read the prompt and input files with your file-reading tool, not `cat`, and write only the JSON the prompt asks for.

## Codex

The `codex` preset runs `codex exec --ephemeral -s read-only --ignore-user-config --disable plugins --disable shell_tool --disable unified_exec --disable apps --json`. The pipeline's own calls therefore load neither your `config.toml` (MCP servers) nor your plugins, and they cannot run commands or read files.

## Antigravity (`agy`)

- `agy` reads this file. The `antigravity` preset runs `agy --output-format json --disable-slash-commands --sandbox -p <message>`.
- `agy` does not read stdin in print mode, so the message is passed as an argument.
- Each call is saved as a conversation: `agy conversations clean` removes them.
- `agy` uses the Google account already signed in on this machine.
- Unlike the Claude and Codex presets, `agy` can read files on the computer while it works on a step, and it loads your global `~/.gemini/GEMINI.md` and skills. No documented switch turns that off. The run summary says so; suggest it only for vacancies the user trusts.
