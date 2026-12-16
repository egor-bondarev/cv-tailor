# Eval: compare models and catch prompt regressions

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

## Evals for the skill itself

[`.claude/skills/cv-tailor/evals/`](../.claude/skills/cv-tailor/evals/README.md) checks how the chat agent drives `cvtailor` by `SKILL.md`, with the built-in `claude plugin eval` and a stub CLI that logs every call. The checked cases:
- a link starts `run --url`;
- a vacancy without a company gets one question;
- "ok" runs `final`;
- letter and resume changes go to `letter` and `revise`;
- the agent asks before `--fix-layout`;
- an unrelated request does not fire the skill.

## Results on the public set

Run `public-2026-12-01b`: 12 vacancies, one repeat, 1–2 December 2026. Sonnet did `analyze`, Opus did `tailor` and `letter`, Codex was the reviewer and the judge. Numbers are means per vacancy unless stated otherwise.

| Step | Result |
|---|---|
| `analyze` | gap precision 0.82, gap recall 0.79, 18 s |
| `tailor` | 3.5 edits, none dropped by the validators, 59 s with the review |
| `tailor`, reviewer | of 42 edits in all: 40 supported, 2 partial, 0 unsupported, after at most one fix round |
| `tailor`, judge | edit score 2.4 of 3, plan score 3.67 of 5; 1 edit scored 0 |
| `letter` | all 12 passed the code checks; the reviewer still flagged 1.83 paragraphs per letter after the fix round |

Judge calibration on the same plans (2 December): 8 of 8 spoiled edits scored 0 or 1; 2% of the 42 original edits scored 0.

With 12 vacancies and one repeat, only large differences between runs mean something.
