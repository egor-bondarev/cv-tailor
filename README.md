# cv-tailor

Tailor your resume to a job posting without making things up.

You paste a job description into a chat with an AI agent. `cv-tailor` picks the best of your base resumes, copies it in Google Drive, and adds targeted edits to the copy as **Google Docs suggestions**. Each edit also gets a comment in the document with its reason, the facts behind it and the reviewer's verdict. You then accept, reject, or edit each one in the document. Every edit must be backed by a fact from your own verified fact base, and code checks this, not the model.

> **Status: design stage.** The design is settled ([DESIGN.md](DESIGN.md), in Russian) and the Google side has been tested. The `cvtailor` CLI is not implemented yet. See [Roadmap](#roadmap).

## How it works

```text
job posting ──► AI: extract requirements ──► AI: pick base resume
                                                   │
             Python: copy the resume in Drive, parse it into blocks
                                                   │
             AI: coverage + relevance analysis ──► AI: edit plan
                                                   │
             Python: validators (facts, numbers, lengths) ──► second model reviews each edit
                                                   │
             Python: apply edits as Google Docs suggestions, verify text and styles
                                                   │
             AI: cover letter ──► Python: checks (facts, numbers, quote, length) ──► second model reviews it
                                                   │
             you: review suggestions and the letter ──► final check ──► PDFs of both
```

- **AI only where language understanding is needed:** reading the job posting, choosing a resume, the analysis, writing the edits, an independent review.
- **Everything else is deterministic Python:** Google API calls, document parsing, validation, building `batchUpdate` requests, verification, reports.
- **No invented facts.** Each edit cites fact ids from `facts.json`. Every number in the new text must match a metric of a cited fact, and facts from one job can't be used in another job's bullets.
- **Originals are never modified.** Edits go into a copy, and only as suggestions.
- **Cover letter next to the copy.** A plain-text Google Doc in the vacancy language, built from the same facts. An optional hook retells one sentence in which the company describes itself, quoted verbatim from the vacancy. Your motivation comes from `profile.yaml`; contacts are added by Python and never sent to a model.
- **Agent-agnostic.** The agent needs only a shell. `cvtailor next` tells it the next step: write JSON for a prompt, ask you a question, or show a summary.

## Requirements

- Python 3.11+
- An AI coding agent with shell access: [Claude Code](https://claude.com/claude-code), Codex CLI, or similar
- Optional: [Codex CLI](https://github.com/openai/codex) for the second-model review
- A Google account with your resumes in Google Docs, plus a free Google Cloud project for OAuth (no billing needed)

## Resume format

The parser expects a Google Doc with this structure (other layouts will fail loudly rather than be guessed):

| Element | Google Docs style |
|---|---|
| Name | Title |
| Target role line | Subtitle |
| Section headers (SUMMARY, TECHNICAL SKILLS, EXPERIENCE, …) | Heading 1 |
| Company | Heading 2 |
| Role and dates (`Title \| Mon YYYY - Mon YYYY`) | Heading 3 |
| Achievements | Bulleted list |
| Skills | Normal text, one `Category: values` line per category |

## Setup

The quick path: create the environment, then let `setup` show one step at a time.

```bash
python3 scripts/bootstrap.py   # finds Python 3.11+, creates .venv, installs cvtailor; safe to run again
.venv/bin/cvtailor setup       # the next thing to do; run it again after each step
```

`setup` runs the checks of `cvtailor doctor` and stops at the first failing one; each step below is one of those checks, in the same order, and `setup` links to it. With the cv-tailor skill, the agent runs `setup` for you. To do it by hand, follow the steps; `cvtailor doctor` shows where you are.

<a id="setup-python"></a>
### 1. Python and the CLI

`python3 scripts/bootstrap.py` needs only the standard library, so it runs on the Python that comes with macOS. It finds Python 3.11 or newer, creates `.venv`, installs the package with `pip install -e '.[dev]'` and checks that the model command answers. By hand:

```bash
python3.13 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/cvtailor --version
```

<a id="setup-config"></a>
### 2. config.yaml and the output folder

The tailored copies go into a Google Drive folder you choose; a subfolder per company is created inside. Give its link:

```bash
cvtailor setup folder https://drive.google.com/drive/folders/<id>
```

It creates `config.yaml` from [config.example.yaml](config.example.yaml) and writes `output_folder_id`. The other settings (limits, models, reviewer) have working defaults; the example explains each.

<a id="setup-model"></a>
### 3. The model tool

`cvtailor run` calls a model command-line tool for every AI step: `ai.executor` in `config.yaml`, `claude` by default (Claude Code), or `codex` or `antigravity`. The tool must be installed and signed in. The second reviewer (`second_reviewer`, `auto` by default) uses Codex when it is installed; without it, edits go unreviewed and the summary says so.

<a id="setup-credentials"></a>
### 4. Google OAuth client

cv-tailor reads and copies your resumes through your own Google Cloud project (free, no billing). Follow [docs/google-setup.md](docs/google-setup.md): create the project, enable the Docs and Drive APIs, set up the consent screen with yourself as a test user, create a **Desktop** OAuth client and save its JSON as `credentials.json` in the repository root.

<a id="setup-token"></a>
### 5. Sign in to Google

```bash
cvtailor login
```

It opens the browser and saves `token.json`. An app in Testing mode signs you out after 7 days; `doctor` then says so, and you run `login` again.

<a id="setup-folder"></a>
### 6. Access to the output folder

Once you are signed in, `doctor` checks that the folder from step 2 is a folder and that you can add files to it. If not, pick another one with `cvtailor setup folder <link>`.

<a id="setup-resumes"></a>
### 7. Resumes

Add each base resume (usually 2-3, one per target role) by its Google Docs link:

```bash
cvtailor resumes add https://docs.google.com/document/d/<id>/edit
cvtailor resumes check      # the layout of every resume, with what to fix in Google Docs
```

`resumes add` checks access and layout, takes the label from the Subtitle and writes `resumes.yaml`. The layout the parser expects is in [Resume format](#resume-format). The fields, if you edit `resumes.yaml` by hand:

| Field | Meaning |
|---|---|
| `id` | short name used in runs and in `facts.json` `used_in` |
| `label` | how the resume is named in questions and the run summary |
| `doc_id` | the part of the Google Doc URL between `/d/` and `/edit` |
| `target_role` | which roles this resume is for; used to pick the resume |
| `editable_companies` | edit priority of employers (Heading 2, as a slug: `Acme Analytics` → `acme-analytics`). Listed employers are priority 1 (main edits); later ones get 2, 3, … and at most one edit each; a map like `{acme: 1, globex: 0}` sets priorities explicitly (0 = read-only). Without it, the two most recent employers are priority 1. Older roles without facts stay read-only |
| `role_map` | optional; only if `cvtailor facts check` or a run reports that a role heading cannot be matched to a `facts.json` role: `acme/senior-sdet: acme-senior-sdet` |

<a id="setup-facts"></a>
### 8. Fact base

Every edit is backed by a fact you verified. Draft the facts with the model, then review them:

```bash
cvtailor facts build [--extra master-cv.pdf]   # several minutes; also writes docs/facts_report.md
cvtailor facts review --unverified --role <role id>
cvtailor facts verify f-001 f-002 …            # the correct ones
cvtailor facts reject f-003                    # the wrong ones
cvtailor facts edit f-004 --claim '…' --verify # reworded
cvtailor facts stats                           # progress per role
cvtailor facts check                           # schema, numbers, quotes against the live resumes
cvtailor facts link f-001 --resume <id> --quote '…'   # tie a fact to a paragraph (approximate quote is fine)
cvtailor facts metric f-001 --value '40 engineers' --meaning '…'
cvtailor facts skill 'Test strategy' --basic   # or --evidence f-002, or --remove
```

Only broken links block a run (a quote not in the resume, an unknown role). Your resume is your own text: a number no fact backs, or a skill without evidence, is a warning. The run keeps it as written; it only cannot use it in an edit until `facts metric`, `facts link` or `facts skill` backs it.

`facts build` reads your resumes and, with `--extra`, a master CV or LinkedIn export (`.txt`, `.md`, `.pdf`), using [prompts/build_facts.md](prompts/build_facts.md); you can also give that prompt to any model by hand. Read the report first: it lists conflicts between sources and questions. Only verified facts are ever used. The first change of a day backs the file up. The schema is in [facts.example.json](facts.example.json).

<a id="setup-profile"></a>
### 9. Profile for the cover letter

Optional, but without it the letter is unsigned and has no motivation:

```bash
cvtailor profile init
cvtailor profile motivation add --text 'Build test infrastructure other engineers rely on.'
cvtailor profile check
```

Write the contacts into `profile.yaml` yourself: they stay local and never go to a model.

- `contacts`: your name signs the letter; email, phone and LinkedIn go above it only with `cover_letter.header: true`.
- `motivation`: what you look for in work, one concrete item per entry. The letter connects these items to what the company says about itself and never invents motivation beyond them.
- `relocation`: your base city and a phrase such as `open to relocation`. It is mentioned only when the vacancy is in another city or country or restricts location.

<a id="setup-gitignore"></a>
### 10. Keep private files out of git

```bash
cvtailor setup gitignore [--fix]
```

Credentials, the token, configs, the profile, the facts, runs and the `*.bak-*` backups of them must be git-ignored and untracked; `--fix` adds missing lines to `.gitignore`.

When `cvtailor doctor` shows no `fail`, paste a vacancy into the skill or run `cvtailor run --url <vacancy link>`.

## Usage

Every command describes itself: `cvtailor --help`, `cvtailor <command> --help`; [docs/cli.md](docs/cli.md) has them all on one page.

**With Claude Code (recommended).** Open Claude Code in the repository root and paste a vacancy: "tailor my resume to this vacancy at Acme: …". The project skill [`.claude/skills/cv-tailor/SKILL.md`](.claude/skills/cv-tailor/SKILL.md) starts `cvtailor run`, which calls the model for every AI step itself (`claude -p`, a fresh small context per step); the chat only relays the resume question and shows the link to the copy. Review the suggestions (each has a comment with its reason and facts) in Google Docs, then say "done" and it runs the final check.

**With Codex or Antigravity.** [`AGENTS.md`](AGENTS.md), which both Codex and the Antigravity CLI (`agy`) read, points the agent to the same `SKILL.md` and adds what differs: network access for `cvtailor`, long command timeouts. Which tool runs the AI steps is a separate setting:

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

## Eval: compare models and catch prompt regressions

`cvtailor eval` runs single steps on a fixed set of past runs, without Google, so models and prompt changes can be compared on numbers.

```bash
cvtailor eval add --from 2026-11-27_acme 2026-11-28_globex   # freeze finished runs into cases (eval/private)
cvtailor eval add --vacancy pm.txt --company Acme --name far-acme-pm --class far   # a vacancy without a run
cvtailor eval run --steps tailor letter                      # the configured models
cvtailor eval run --steps tailor --models sonnet opus --repeat 2
cvtailor eval run --steps extract route --executor codex
cvtailor eval run --steps tailor --baseline eval/results/<earlier>   # show each metric's change
cvtailor eval judge eval/results/<stamp>                     # grade the tailor plans for the vacancy
cvtailor eval calibrate-judge eval/results/<stamp>           # check the judge on spoiled plans first
```

- **A case** is a frozen run: the vacancy, the resume copy as the run read it, the resume summaries for routing, and the run's own `extract` and `analyze` outputs.
- **Frozen inputs.** A step is evaluated on those inputs, so a new model for one step does not change what the others see. Nothing touches Google and no edits are applied.
- **A case without a run** (`--vacancy`): useful for far vacancies you would not tailor a resume for.
  - It takes the resume snapshot from a case of the same base resume (`--resume`; by default the most frequent one in the set).
  - It builds the reference `extract` and `analyze` once, with the configured models and without Google.
  - For a `far` case no base resume is right, so routing reports only its confidence.
- **The public set** (`eval/public`) needs none of your data: a fictional QA candidate (`candidate/`: three resumes as plain text, `facts.json`, `profile.yaml`) and 12 fictional vacancies, 4 per class. Its facts and profile replace yours for the run, and its resumes are rendered into document JSON instead of read from Google. Run it with `--set eval/public`; `eval add --vacancy --set eval/public` renders the resume snapshot from the candidate.
- **`labels.yaml`.** It is drafted from the run: `class` (`core`, `adjacent` or `far`), `expected_resume` and `expected_gaps`. Check the fields and set `draft: false`.
  - **Drafted gaps are the model's own.** On far vacancies the model tends to mark missing experience as `partial`. Add the must-haves you could not back with your facts, or the gap recall rewards that generosity.
- **Metrics:**
  - `route`: right choice;
  - `analyze`: gap precision and recall against the labels;
  - `tailor`: ops, ops dropped by the validators, reviewer `partial` / `unsupported`, fix rounds;
  - `letter`: passed, length, reviewer flags;
  - every step: retries, model time, tokens and cost.
- **The judge** (`eval judge`) grades what the reviewer does not: whether each tailor edit makes the resume a better answer to the vacancy.
  - A second model (Codex by default, `--judge claude|antigravity`) scores each edit 0–3 with a named problem (`off_target`, `keyword_stuffing`, `lost_specifics`, `vague`, `no_change`, `worse_wording`) and the plan 1–5; the prompt is `prompts/judge_tailor.md`.
  - It writes `judge.json` next to each plan and adds `judge_ops` (mean edit score), `judge_harmful` (edits scored 0) and `judge_plan` to `results.jsonl` and `summary.md`.
  - `eval calibrate-judge` takes the plans of a results folder, spoils one edit of each and checks that the judge scores the spoiled edit low and the untouched ones as before. It writes `judge-calibration.md`.
  - **Cost.** Each plan gets one of the five spoils, rotated so every kind is covered: two judge calls per plan. `--all-spoils` spoils every plan in every way that fits, about 2.5 times the calls. Both commands report the tokens the judge tool used. One Codex call takes about 20 thousand input tokens, most of them Codex's own instructions, so judge only when you change the judge or want a new number.
- **Repeats.** Model answers vary, so `--repeat` runs each case more than once, and `_sd` columns show the spread. With a small set only large differences are real.
- **Results** go to `eval/results/<stamp>/`: `results.jsonl`, `summary.md` and every step run's folder. The set and the results hold your resume and real vacancies, so both folders are git-ignored.

### Evals for the skill itself

[`.claude/skills/cv-tailor/evals/`](.claude/skills/cv-tailor/evals/README.md) checks how the chat agent drives `cvtailor` by `SKILL.md`, with the built-in `claude plugin eval` and a stub CLI that logs every call. The checked cases:
- a link starts `run --url`;
- a vacancy without a company gets one question;
- "ok" runs `final`;
- letter and resume changes go to `letter` and `revise`;
- the agent asks before `--fix-layout`;
- an unrelated request does not fire the skill.

## Privacy

- Your resumes, facts, configs, runs, Google tokens and the `*.bak-*` backups the commands make before changing them are git-ignored. `cvtailor setup gitignore` checks that (`--fix` adds missing lines); `git status --ignored` shows it before you push a fork.
- The job posting, resume blocks, and verified facts are sent to the AI agent you use, to the tool set in `ai.executor` (Anthropic, OpenAI or Google), and to the reviewer in `second_reviewer`. Keep `facts.json` free of personal data. The prompt tells the model to leave it out.
- From `profile.yaml`, only the motivation items and the relocation base are sent to the model. Contacts are written into the letter document by Python.
- `credentials.json` and `token.json` give access to your whole Drive. Keep them local. You can revoke access at <https://myaccount.google.com/permissions>.

## Roadmap

| Milestone | Scope | Status |
|---|---|---|
| M0 | Docs API experiments: copy, edit, suggestions mode, OAuth | done |
| M1 | Fact base: `facts.json` + `facts check` | done |
| M2 | `google_api`, parser, request builder, `verify`, `final` | done |
| M3 | Run state machine, AI step prompts, validators, second-model review, reports | done |
| M4 | Agent skill, end-to-end run | done |

Later: a fully scripted `cvtailor run` (AI steps via a headless agent CLI), page-count check, an HTML review page.

## Repository layout

```text
AGENTS.md              instructions for Codex and Antigravity (points to the skill)
DESIGN.md              design document (Russian)
docs/cli.md            reference of every command (generated by scripts/gen_cli_docs.py)
docs/google-setup.md   Google Cloud + OAuth setup
prompts/               prompts for AI steps (extract … tailor, review, cover_letter, review_letter, build_facts)
scripts/               bootstrap.py (first setup step), gen_cli_docs.py, google_check.py
src/cvtailor/          the CLI
*.example.*            config and data examples
```

## License

[MIT](LICENSE)
