---
name: cv-tailor
description: Tailor one of the user's base resumes in Google Docs to a job posting and write a cover letter for it, using only verified facts, by driving the `cvtailor` CLI step by step. Use when the user pastes a vacancy / job description or a link to one and asks to adapt, tailor or prepare a resume or a cover letter for it (in any language), asks to change, shorten or fit a cover letter to a character limit, asks to change the tailored resume after reviewing it, or asks to continue or finish a cv-tailor run ("проверь", "готово", "ок", "final").
---

# cv-tailor: run the pipeline

You are the chat front end of a deterministic pipeline. The `cvtailor` CLI decides every step and, in the normal mode, calls the model for every AI step itself (`cvtailor run`): you start the run, relay questions, and present the result. Only if scripted calls are unavailable do you write the AI steps yourself (manual mode, section 4).

## 0. Before the first command

- Work from the repository root (the folder with `pyproject.toml` and `prompts/`).
- Find the CLI once and reuse it: `CVT="$(command -v cvtailor || echo .venv/bin/cvtailor)"`, then check `"$CVT" --version`. If it is missing, run `python3 scripts/bootstrap.py` (it creates `.venv` and installs the CLI) and check again.
- Run `"$CVT" doctor --json` once per session. With no `"status": "fail"`, go on silently. With a fail, set up first: call `"$CVT" setup --json` and follow its one action, then call it again, until `"action": "done"`:
  - `run`: run its `command`, show the user the output if it failed, then call `setup` again.
  - `ask_user`: ask its `question` in one short message; put the answer, in single quotes, in place of `{answer}` in its `command`, run it, show the user what it printed, then call `setup` again.
  - `user_action`: tell the user its `text` in plain words; when it has a `command` (such as `cvtailor login`, which opens a browser to sign in), run it for them. Wait until the user says it is done, then call `setup` again.
    For step `facts`, review in batches: run `"$CVT" facts review --unverified --role <role>` one role at a time (`facts stats` lists the roles), show the facts as they are, and ask which are wrong. Then run `facts verify <ids>` for the correct ones, `facts reject <ids>` for the wrong ones, and `facts edit <id> --claim '…' --verify` for the ones the user rewords. Never verify a fact the user did not confirm.
    When `facts check` lists problems or warnings, each line names its command: `facts link` (tie a fact to a resume paragraph; an approximate quote is fine), `facts metric` (a number the fact states), `facts skill --basic / --evidence / --remove`. Propose the fix for each in plain words and run it only after the user agrees. Warnings never block a run: the resume is the user's own text, so do not press them to fix one.
  - `done`: pass on the `warnings` in one line each, then continue with the user's request.
- Never open `docs/facts.json`, `token.json`, `credentials.json`, `config.yaml`, `resumes.yaml` or `profile.yaml`: everything you need is in the files the CLI points you to.
- Run `run` and `next` with the longest Bash timeout you have (600 s): one call may run several model steps, copy a document, apply edits and wait for the second-model reviewer.

## 1. Start a run

You need the vacancy text and the company name. If the company is not obvious from the message, ask for it in one short question.

```bash
cat > /tmp/cvtailor-vacancy.txt <<'EOF'
<vacancy text exactly as the user gave it; drop salary/benefits only if very long>
EOF
"$CVT" run --json --company "<Company>" < /tmp/cvtailor-vacancy.txt
```

Add `--resume <id>` only if the user named the base resume. If the user said why they want this company, add `--why "<their words>"`: it becomes the letter's motivation for this run. Use a scratch directory instead of `/tmp` if your environment provides one. Progress lines go to stderr; the last stdout line is one JSON action.

**If the user gave a link instead of the text**, let the CLI download it: `"$CVT" run --json --url "<link>" < /dev/null` (add `--company "<Company>"` if the user named it). The company is taken from the page when the page states it.
- `say` with "company name not found on the page": take the company from the user's message or the link's site if it is unambiguous, otherwise ask; then run the same command with `--company`.
- `say` with "cannot read the vacancy page" (the site needs a browser or a sign-in, as LinkedIn does): read the page with your own web tool and pass the vacancy text on stdin with the same `--url` (and `--company`), as in the block above. If you cannot read it either, ask the user to paste the text.

## 2. The loop

| `action` | What you do |
|---|---|
| `continue` | The time budget of one call was spent; run `"$CVT" run --json` again right away. |
| `ask_user` | Show `question` and the numbered `options` to the user and stop. When they answer, run `"$CVT" run --json --answer "<their answer or option number>"`. |
| `say` | Show `text` to the user verbatim. If it is the run summary (starts with `Resume copy:`), go to step 3. If it says an AI call failed because the model command is missing or not signed in, tell the user. Offer two ways out: they can set `ai.executor` in `config.yaml` to a tool they have (`claude`, `codex`, `antigravity`), or you can switch to manual mode (section 4). Otherwise explain the problem in one or two sentences and stop. |
| `auth` | Tell the user to run `cvtailor login` (it opens a browser for Google sign-in) and to tell you when done; then run `"$CVT" run --json`. |
| `done` | Tell the user the run is finished and give the document link. |
| `ai` | Only in manual mode (section 4). |

Do not read prompts, packs or other run files in this mode: the model calls happen outside this chat.

## 3. After the run summary

Tell the user, in their language and briefly:
- the link to the copy and that every edit is a suggestion they must accept, reject or edit in Google Docs;
- the edits flagged by the reviewer (`partial` / `unsupported`) and the must-have gaps from the summary;
- that each edit has a comment in the document with its reason, the facts behind it and the reviewer's verdict (the same is in `review.md` in the run folder); the comments can be resolved or deleted after review;
- the cover letter link, its length, the hook (strong, weak or not found) and whether relocation is mentioned; paragraphs the reviewer flagged; any `Letter note` (for example, no name in `profile.yaml`). If the summary says the letter was not written, say why and offer `"$CVT" letter`.

If the letter summary does not list `why-this-company` among the motivation used, ask once, in one short sentence, why the user wants this particular company. Say it is optional and makes the letter more personal. If they answer, run `"$CVT" letter --json --why "<their words>"` and show the new letter part. If they do not answer, do not ask again.

Then wait. The user reviews the suggestions and reads the letter.

- **Changes to the letter** ("убери второе достижение", "короче", "the form allows 900 characters"): run `"$CVT" letter --json --feedback "<their request, in their words>"`, add `--short` for a short letter or `--max-chars N` for a field limit. Show the new letter part of the text; repeat as often as needed. The letter document is rewritten in place. If the user edited it by hand, the tool keeps that document and writes a new one; tell them.
- **Changes to the resume** ("убери буллет про Kubernetes", "сильнее про нагрузочное тестирование", "короче summary"): first make sure every suggestion in the copy is accepted or rejected (hand edits are fine); if not, ask the user to resolve them. Then run `"$CVT" revise --json --feedback "<their request, in their words>"`. It plans and applies a new round of suggestions on the same copy and stops with a new run summary: report it as above (new edits, reviewer flags, comments). If it says suggestions are still pending, tell the user to resolve them and run it again. The letter is not rewritten; use `letter` for that. Repeat as often as needed.
- **"ок" / "готово" / "done" / "проверь":** run `"$CVT" final` and report its text:
  - whether the check passed;
  - how many edits were accepted, edited or rejected;
  - the PDF links (resume and letter) in the company folder, or why they were not exported yet (suggestions left unresolved, or a role split across pages).

  Ask whether any accepted edit is not backed by facts; if they name one, note it for the project owner.

If the text suggests `--fix-layout`, a role is split across pages and the PDFs were not exported. Ask the user whether to move that role to the next page. (A split that moving would not fix, such as a role that starts high on its page, is only reported: the PDFs are exported as they are.)
- On their yes, run `"$CVT" final --fix-layout`. It edits the copy directly (page breaks only, no text), reports what it moved, and exports the PDFs.
- If they want to keep the layout, run `"$CVT" final --keep-layout`.

## 4. Manual mode (no scripted model calls)

Use only when `cvtailor run` cannot call the model (for example, the `claude` command is missing or not signed in) and the user agrees. Drive the run with `"$CVT" next` instead of `run`: it prints one JSON action; do what it says, then call `next` again.

- `ai`: read the whole file at `prompt`, then the file at `input`, each with your file-reading tool (not `cat`: the input is often 25–30 KB and shell output gets cut). Write **only** the JSON object the prompt specifies to the path in `output` (no prose, no code fences). Then call `next`.
- Other actions: as in the table above, with `next` in place of `run --json`.
- Resume changes after the summary: `"$CVT" revise --feedback "<request>" --no-run`, then `"$CVT" next --from revise`.
- Every claim must come from the facts in the input; respect each fact's `note`; keep the fact's own verb and numbers. In `tailor`, check each `new_text` against its block's `max_chars` and the total against `editable_total_max`.
- If the action has non-empty `errors`, this is a retry. Read the `Errors from previous attempt` section at the top of the input and your previous answer (the newest `<output>.attemptN` file next to `output`); fix exactly those errors and keep the parts that were fine.
- On a retry the file at `output` **no longer exists**: the CLI renamed your previous answer to `<output>.attemptN`. Write a new `output` file, check that it was written, and only then call `next`. Do not chain `next` after a command that may fail.
- Errors with rule `review` come from the independent fact checker: rewrite only the quoted fragments of those ops.
- Do not read the project's source code (`src/`) to work out a rule: the prompt states the rules and each error message says what to fix.

## Recovering

- A step is blocked (`say` about invalid output after retries, facts problems, role mapping): explain, and after the cause is fixed run `"$CVT" run --json --from <step>` as the text suggests.
- To continue an older run: `"$CVT" run --json --run runs/<run-folder>`.
- Never edit files in `runs/` (in manual mode: only the `output` path of the current `ai` action).
