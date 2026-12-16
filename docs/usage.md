# Usage

Every command describes itself: `cvtailor --help`, `cvtailor <command> --help`; [docs/cli.md](cli.md) has them all on one page.

**With Claude Code (recommended).** Open Claude Code in the repository root and paste a vacancy: "tailor my resume to this vacancy at Acme: …". The project skill [`.claude/skills/cv-tailor/SKILL.md`](../.claude/skills/cv-tailor/SKILL.md) starts `cvtailor run`, which calls the model for every AI step itself (`claude -p`, a fresh small context per step); the chat only relays the resume question and shows the link to the copy. Review the suggestions (each has a comment with its reason and facts) in Google Docs, then say "done" and it runs the final check.

**With Codex or Antigravity.** [`AGENTS.md`](../AGENTS.md), which both Codex and the Antigravity CLI (`agy`) read, describes the tool in short, points the agent to the same `SKILL.md` and adds what differs: network access for `cvtailor`, long command timeouts. Which tool runs the AI steps is a separate setting:

| Setting in `config.yaml` | Values | Default |
|---|---|---|
| `ai.executor` | `claude`, `codex`, `antigravity`, `custom` (your own `ai.command`) | `claude` |
| `ai.executors` | a different preset for single steps, e.g. `{extract: codex, route: codex}` | none |
| `ai.models` | model per step | claude: sonnet, opus for `tailor` and `letter`; codex, antigravity: the tool's own default (`agy models` lists Antigravity's) |
| `second_reviewer` | `auto` (codex if installed), `claude`, `codex`, `antigravity`, `custom` (`reviewer_command`), `none` | `auto` |

The presets run each tool in an empty temp dir. The vacancy text is untrusted input, so a step must not be able to read files: a prompt injection in a job page could otherwise pull `token.json` or `facts.json` into the answer.

| Preset | What it can do while running a step |
|---|---|
| `claude` | Tools off. Your MCP servers and global settings are not loaded. |
| `codex` | Shell, apps and plugins off; your `config.toml` is ignored. |
| `antigravity` | Can read files and loads your global `~/.gemini/GEMINI.md` and skills: `agy` has no documented switch for either. It runs with `--sandbox`, which restricts the terminal. The run summary warns about this. It does not read stdin, so the message is passed as an argument. |

The Claude and Codex rows were checked live with a file outside the temp dir. Gemini CLI is not supported: Google replaced it with the Antigravity CLI. When one model family both writes and reviews, the summary warns that the review is weaker; nothing stops the run.

**From a terminal.**

```bash
cvtailor run --company "Acme" < vacancy.txt   # add --resume ID to skip resume choice
cvtailor run --url https://jobs.example.com/123 # or download the vacancy page (company from the page)
cvtailor run --answer 1                         # if it stopped with a question
cvtailor final                                  # after you accepted/rejected suggestions in Docs
cvtailor final --fix-layout                     # if final says a role is split across two pages
cvtailor letter --feedback "drop the second achievement"  # rewrite the cover letter of the current run
cvtailor letter --why "I use their product every day"  # your reason for this company, for the letter
cvtailor letter --short                         # 650-900 characters (default full: 1300-1800)
cvtailor letter --max-chars 900                 # a site with a field limit
cvtailor revise --feedback "drop the Kubernetes bullet, stress load testing more"  # re-edit the resume copy
```

`run` stops only when it needs you: a question, the summary, Google sign-in, or `continue` after its time budget (`ai.max_run_seconds`, so a chat agent's shell call does not time out; just run it again). `--non-interactive` takes the top-ranked resume without asking, `--json` prints the stopping action as one JSON line, `--from STEP` restarts from a step. Model calls and their tokens are logged to `runs/<run>/ai_calls.jsonl`.

`--url` downloads the page (http(s) only, 20 s timeout, 3 MB limit, no cookies) and keeps `vacancy.url`, `vacancy.html` and the extracted `vacancy.txt` in the run folder. Role, company and description come from the schema.org `JobPosting` block many job boards embed, otherwise from the page's visible text; `--company` is needed only when the page does not name the company. Pages that need a browser or a sign-in (LinkedIn) give almost no text: then pass the text on stdin with the same `--url` (the terminal asks you to paste it).

The cover letter goes into a Google Doc in the company folder, named `Cover Letter - <Role> - <Name>` like the resume copy `CV - <Role> - <Name>` (the role as the vacancy page states it; without a name in `profile.yaml`, the company); `cvtailor final` exports it and the resume as `Cover Letter - <Role> - <Name>.pdf` and `CV - <Role> - <Name>.pdf`. `cvtailor run` writes and reviews it in parallel with the resume edits, because it needs only the vacancy, the analysis and the facts. In manual mode it is written after the edits. The letter is signed with the name from `profile.yaml` (`cvtailor profile name '<your name>'`). The contacts header is off by default, because a letter is usually pasted into a form or an e-mail; set `cover_letter.header: true` to add it for a PDF attachment. The run summary shows its link and length, the hook (strong, weak, or not found), the motivation items used, whether relocation is mentioned and why, and the second model's verdict per paragraph. `cvtailor letter` rewrites it with your requests (they accumulate), a shorter mode or a character limit, and updates the same document; if you edited the document by hand, it is kept and a new one is written. Set `cover_letter.enabled: false` in `config.yaml` to skip the letter.

`cvtailor revise` re-edits the resume after you looked at the suggestions: say what to change, and it plans and applies a new round of suggestions on the same copy, with the same validators, second-model review, verify step and comments. Accept or reject every suggestion first: the round starts from the copy as it is now, your hand edits included, and refuses while suggestions are pending. The previous round's files move to `runs/<run>/rounds/<n>/`; requests accumulate. The cover letter is kept (change it with `cvtailor letter`). `final` counts accepted, edited and rejected edits over all rounds.

`final`, once no suggestions remain and the check passes, exports the resume and the letter to PDF in the company folder (`--no-export` skips it; a later `final` replaces those files). If a role is split across pages, it exports nothing until you choose: `--fix-layout` moves the role and exports, `--keep-layout` exports as it is. It also checks that no role starts on one page and ends on the next. `--fix-layout` fixes such a role directly in the copy: a page break before its heading, and the manual page break right after it (which would now leave a near-empty page) removed; it re-checks until every role fits.

**Manual mode.** `cvtailor init` + `cvtailor next` hand every AI step to an agent instead: `next` returns `ai` (write JSON for a prompt), `ask_user` (answer with `--answer`), `say`, `auth` or `done`. Useful when no model command is available.
