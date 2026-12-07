# cvtailor command reference

Generated from the command definitions by `scripts/gen_cli_docs.py`; do not edit by hand.

```text
usage: cvtailor [-h] [--version] <command> ...

Tailor a Google Docs resume to a job posting with verified facts only, and write a cover letter
for it.

positional arguments:
  <command>
    doctor    check the setup: model command, Google sign-in and access, resumes, facts, profile
    setup     the next setup step to do, one at a time (uses the doctor checks)
    login     sign in to Google (opens a browser)
    resumes   base resumes: add one from its link, check the layout
    facts     the fact base: build, review, verify, check
    profile   your profile for cover letters: create, check, name, motivation
    run       run the pipeline, calling the model for every AI step, until it needs you
    final     check the copy after you resolved all suggestions in Google Docs
    letter    write the cover letter of a run again: with requested changes, shorter, or within a
              limit
    revise    re-edit the tailored resume copy of a run from the candidate's requests
    init      start a run; vacancy text on stdin or --url
    next      advance the current run and print the next action as JSON
    eval      eval set: freeze runs into cases, run steps with other models, compare

options:
  -h, --help  show this help message and exit
  --version   show program's version number and exit

setup:   doctor, setup, login, resumes, facts, profile
work:    run, final, letter, revise
manual:  init, next (you write the AI steps yourself)
quality: eval

Start with `cvtailor setup`. `cvtailor <command> --help` describes each command; docs/cli.md has them all.
```

## cvtailor doctor

```text
usage: cvtailor doctor [-h] [--offline] [--json] [--repo REPO]

Check every setup step and print ok / warn / fail with one line of what to do. Exit code 0: no
fail; 1: at least one fail. Reads the local files and, unless --offline, Google (opens the output
folder and every resume). Never opens a browser.

options:
  -h, --help   show this help message and exit
  --offline    skip the checks that call Google
  --json       print a JSON list of {step, status, message, fix}
  --repo REPO  repository root (default: the current directory)

examples:
  cvtailor doctor
  cvtailor doctor --offline
  cvtailor doctor --json
```

## cvtailor setup

```text
usage: cvtailor setup [-h] [--step STEP] [--json] [--repo REPO] {folder,gitignore} ...

Run the doctor checks and print the one next thing to do. Actions: run (a command to run now),
ask_user (ask the question, then run the command with the answer in place of {answer}),
user_action (something the user does, e.g. in a browser, with a command when one helps), done
(setup complete; lists warnings). After a run or user_action, call setup again. Calls Google. Exit
code 0.

positional arguments:
  {folder,gitignore}
    folder            set the Drive folder for tailored copies from its link
    gitignore         check that private files stay out of git

options:
  -h, --help          show this help message and exit
  --step STEP         show this step even when it passes: python, config, model, credentials,
                      token, folder, resumes, facts, profile, gitignore
  --json              print {"action", "step", "text", "question"?, "command"?, "then"?, "docs"?,
                      "warnings"?}
  --repo REPO         repository root (default: the current directory)

examples:
  cvtailor setup
  cvtailor setup --json
  cvtailor setup --step token
```

## cvtailor setup folder

```text
usage: cvtailor setup folder [-h] [--repo REPO] link

Take the folder id from a Drive folder link, check that it is a folder you can add files to (when
signed in to Google), and write it as output_folder_id in config.yaml. Creates config.yaml from
config.example.yaml if it is missing; otherwise keeps its comments and saves the old file as
config.yaml.bak-<time>. Exit code 0: written; 1: bad link or the folder fails the check.

positional arguments:
  link         the folder's Drive link, or its id

options:
  -h, --help   show this help message and exit
  --repo REPO  repository root (default: the current directory)

examples:
  cvtailor setup folder https://drive.google.com/drive/folders/1AbC...
  cvtailor setup folder 1AbC...
```

## cvtailor setup gitignore

```text
usage: cvtailor setup gitignore [-h] [--fix] [--repo REPO]

Check that credentials, the token, configs, the profile, the facts, runs and the backups of them
are in .gitignore and not tracked by git. With --fix, append the missing lines to .gitignore.
Tracked files are only reported, with the git command that untracks them. Exit code 0: all private
files are ignored and untracked.

options:
  -h, --help   show this help message and exit
  --fix        append the missing lines to .gitignore
  --repo REPO  repository root (default: the current directory)

examples:
  cvtailor setup gitignore
  cvtailor setup gitignore --fix
```

## cvtailor resumes

```text
usage: cvtailor resumes [-h] {add,check} ...

Base resumes in resumes.yaml: add one from its Google Docs link, check the layout of all.

positional arguments:
  {add,check}
    add        add a base resume to resumes.yaml from its Google Docs link
    check      check the layout of the resumes in resumes.yaml

options:
  -h, --help   show this help message and exit
```

## cvtailor resumes add

```text
usage: cvtailor resumes add [-h] [--label LABEL] [--id RESUME_ID] [--focus FOCUS] [--repo REPO]
                            link

Read the document (you must be signed in), check its layout, and add it to resumes.yaml. The label
defaults to the Subtitle (the headline under your name) up to '|', the id to the label as a slug,
the target role to the whole Subtitle. Keeps the file's comments, replaces a file that holds only
the example's entries, backs up the old file. Exit code 0: added; 1: not added (bad link, no
access, a layout problem, a taken id).

positional arguments:
  link            the document's Google Docs link, or its id

options:
  -h, --help      show this help message and exit
  --label LABEL   short name, shown in questions and the run summary (default: from the Subtitle)
  --id RESUME_ID  id in resumes.yaml (default: the label as a slug)
  --focus FOCUS   the role this resume targets, for picking a resume per vacancy (default: the
                  Subtitle)
  --repo REPO     repository root (default: the current directory)

examples:
  cvtailor resumes add https://docs.google.com/document/d/1AbC.../edit
  cvtailor resumes add 1AbC... --label 'QA Lead' --focus 'QA lead for a product team'
```

## cvtailor resumes check

```text
usage: cvtailor resumes check [-h] [--id RESUME_ID] [--repo REPO]

Read every resume in resumes.yaml (or one) and print what keeps it from being edited, in Google
Docs terms. Calls Google. Exit code 1 when a resume cannot be used.

options:
  -h, --help      show this help message and exit
  --id RESUME_ID  check only this resume
  --repo REPO     repository root (default: the current directory)

examples:
  cvtailor resumes check
  cvtailor resumes check --id senior-sdet
```

## cvtailor profile

```text
usage: cvtailor profile [-h] {init,check,name,motivation} ...

Your profile for cover letters (profile.yaml): create it, check it, change the motivation list.
You write the contacts yourself.

positional arguments:
  {init,check,name,motivation}
    init                create profile.yaml with empty contacts
    check               show what profile.yaml holds
    name                set the name that signs your letters
    motivation          add or remove what you look for in work

options:
  -h, --help            show this help message and exit
```

## cvtailor profile init

```text
usage: cvtailor profile init [-h] [--repo REPO]

Create profile.yaml from profile.example.yaml with its comments, but without the example's
contacts, motivation and relocation. Does nothing when the file exists. Write the contacts
yourself: they stay local and never go to a model.

options:
  -h, --help   show this help message and exit
  --repo REPO  repository root (default: the current directory)

examples:
  cvtailor profile init
```

## cvtailor profile check

```text
usage: cvtailor profile check [-h] [--repo REPO]

Validate profile.yaml and print which contacts are filled (not their values), the motivation items
and the relocation base. Exit code 1 when the file is missing or invalid.

options:
  -h, --help   show this help message and exit
  --repo REPO  repository root (default: the current directory)

examples:
  cvtailor profile check
```

## cvtailor profile name

```text
usage: cvtailor profile name [-h] [--repo REPO] name

Set contacts.name in profile.yaml: it signs the cover letter and goes into the PDF file names (CV
- <role> - <name>). Changes only that line; backs up the old file. The name stays local and never
goes to a model.

positional arguments:
  name         your full name, as it should appear under the letter

options:
  -h, --help   show this help message and exit
  --repo REPO  repository root (default: the current directory)

examples:
  cvtailor profile name 'Jane Doe'
```

## cvtailor profile motivation

```text
usage: cvtailor profile motivation [-h] {add,remove} ...

The motivation list: what you look for in work, one concrete item each.

positional arguments:
  {add,remove}
    add         add one motivation item
    remove      remove one motivation item

options:
  -h, --help    show this help message and exit
```

## cvtailor profile motivation add

```text
usage: cvtailor profile motivation add [-h] --text TEXT [--id ID] [--repo REPO]

Add one concrete thing you look for in work. The letter connects these items to what a company
says about itself and never invents motivation beyond them. Rewrites only the motivation list
(comments inside it are not kept); backs up the old file.

options:
  -h, --help   show this help message and exit
  --text TEXT  one concrete item, one sentence
  --id ID      lowercase id with hyphens (default: from the first words of the text)
  --repo REPO  repository root (default: the current directory)

examples:
  cvtailor profile motivation add --text 'Build test infrastructure other engineers rely on.'
  cvtailor profile motivation add --id product-vision --text 'A company that knows what it builds and why.'
```

## cvtailor profile motivation remove

```text
usage: cvtailor profile motivation remove [-h] [--repo REPO] id

Remove a motivation item by id; backs up the old file.

positional arguments:
  id           the motivation item's id (profile check lists them)

options:
  -h, --help   show this help message and exit
  --repo REPO  repository root (default: the current directory)

examples:
  cvtailor profile motivation remove product-vision
```

## cvtailor facts

```text
usage: cvtailor facts [-h] {check,stats,review,verify,reject,edit,build,link,metric,skill} ...

The fact base (facts.json): draft it with the model, review it, verify, reject or edit facts,
check it against the resumes.

positional arguments:
  {check,stats,review,verify,reject,edit,build,link,metric,skill}
    check               validate facts.json and its quotes against the resumes
    stats               how many facts are verified, per role
    review              list facts compactly, per role, for checking
    verify              mark facts as verified (true and correct)
    reject              delete wrong facts
    edit                change the wording of a fact
    build               draft facts.json with a model from your resumes (and a master CV file)
    link                tie a fact to the resume paragraph that states it
    metric              add or remove a number a fact states
    skill               mark a skill basic, give it evidence, or remove it

options:
  -h, --help            show this help message and exit
```

## cvtailor facts check

```text
usage: cvtailor facts check [-h] [--offline] [--repo REPO]

Validate facts.json: the schema, role and skill references, numbers in claims against the metrics,
unresolved conflict notes. Unless --offline, also that every used_in quote is in the live resume
and every number in a covered resume block is backed by a fact. Exit code 1 on any problem.

options:
  -h, --help   show this help message and exit
  --offline    skip reading resumes from Google
  --repo REPO  repository root (default: current directory)

examples:
  cvtailor facts check
  cvtailor facts check --offline
```

## cvtailor facts stats

```text
usage: cvtailor facts stats [-h] [--repo REPO]

Count verified facts per role. Reads facts.json only.

options:
  -h, --help   show this help message and exit
  --repo REPO  repository root (default: the current directory)

examples:
  cvtailor facts stats
```

## cvtailor facts review

```text
usage: cvtailor facts review [-h] [--role ROLE] [--unverified] [--repo REPO]

Print facts grouped by role: id, [ok] verified or [--] not, type, claim, then the resumes that
already say it, metrics and notes. Reads facts.json only.

options:
  -h, --help    show this help message and exit
  --role ROLE   only this role id
  --unverified  only facts not verified yet
  --repo REPO   repository root (default: the current directory)

examples:
  cvtailor facts review --unverified
  cvtailor facts review --role acme-senior-sdet
```

## cvtailor facts verify

```text
usage: cvtailor facts verify [-h] [--undo] [--repo REPO] ID [ID ...]

Mark facts verified; only verified facts are used for edits. Writes facts.json; the first change
of a day saves the old file as facts.json.bak-<date>.

positional arguments:
  ID           fact ids, e.g. f-001

options:
  -h, --help   show this help message and exit
  --undo       mark them not verified instead
  --repo REPO  repository root (default: the current directory)

examples:
  cvtailor facts verify f-001 f-002 f-007
  cvtailor facts verify f-003 --undo
```

## cvtailor facts reject

```text
usage: cvtailor facts reject [-h] [--repo REPO] ID [ID ...]

Delete facts and their evidence links; a skill whose only evidence goes is removed too. Writes
facts.json (backup as for verify).

positional arguments:
  ID           fact ids, e.g. f-012

options:
  -h, --help   show this help message and exit
  --repo REPO  repository root (default: the current directory)

examples:
  cvtailor facts reject f-012 f-013
```

## cvtailor facts edit

```text
usage: cvtailor facts edit [-h] --claim CLAIM [--verify] [--repo REPO] ID

Replace a fact's claim. A number the fact's metrics do not hold is kept, with a warning: edits
cannot use it until `facts metric` adds it. Writes facts.json (backup as for verify).

positional arguments:
  ID             the fact id, e.g. f-004

options:
  -h, --help     show this help message and exit
  --claim CLAIM  the new wording
  --verify       also mark it verified
  --repo REPO    repository root (default: the current directory)

examples:
  cvtailor facts edit f-004 --claim 'Mentored four QA engineers.' --verify
```

## cvtailor facts build

```text
usage: cvtailor facts build [-h] [--extra EXTRA] [--out OUT] [--force] [--timeout TIMEOUT]
                            [--repo REPO]

Read every resume in resumes.yaml (you must be signed in) and, with --extra, a master CV or a
LinkedIn export (.txt, .md or .pdf), and ask the model of the tailor step to draft facts.json by
prompts/build_facts.md. Every fact is unverified. Links the program can disprove (quotes not in
the resume, unknown skills) are removed; claims are never changed. Writes facts_report.md next to
it. Refuses to replace a file with verified facts without --force; a replaced file is backed up.
Takes several minutes and calls the model once (twice on a failure).

options:
  -h, --help         show this help message and exit
  --extra EXTRA      a master CV or LinkedIn export: .txt, .md or .pdf
  --out OUT          write here instead of facts_path from config.yaml
  --force            replace a facts file that has verified facts
  --timeout TIMEOUT  seconds for the model call (default 900)
  --repo REPO        repository root (default: the current directory)

examples:
  cvtailor facts build
  cvtailor facts build --extra ~/master-cv.pdf
  cvtailor facts build --out /tmp/facts-draft.json
```

## cvtailor facts link

```text
usage: cvtailor facts link [-h] --resume RESUME [--quote QUOTE] [--remove] [--repo REPO] ID

Add a used_in link: the fact backs this paragraph of the resume (its numbers, and what edits may
keep). The quote may be approximate: the command reads the resume (you must be signed in), finds
the paragraph it matches clearly and stores that paragraph's exact text; when no paragraph matches
clearly, it shows the closest two and changes nothing. With --remove it drops the fact's links to
that resume (only the one with --quote, when given) without reading the resume. Writes facts.json
(backup as for verify).

positional arguments:
  ID               the fact id, e.g. f-001

options:
  -h, --help       show this help message and exit
  --resume RESUME  the resume id from resumes.yaml
  --quote QUOTE    the paragraph text, or a part of it; approximate is fine
  --remove         remove the link instead of adding one
  --repo REPO      repository root (default: the current directory)

examples:
  cvtailor facts link f-001 --resume senior-sdet --quote 'shared test platform used by 40 engineers'
  cvtailor facts link f-020 --resume senior-sdet --remove
```

## cvtailor facts metric

```text
usage: cvtailor facts metric [-h] [--value VALUE] [--meaning MEANING] [--remove VALUE]
                             [--repo REPO]
                             ID

Add a metric to a fact, so edits may use its number. Its numbers must already be in the fact's
claim or one of its quotes: change the claim first otherwise. --remove drops a metric by its
value. Writes facts.json (backup as for verify).

positional arguments:
  ID                 the fact id, e.g. f-001

options:
  -h, --help         show this help message and exit
  --value VALUE      the number with its unit, as the fact states it
  --meaning MEANING  what the number counts
  --remove VALUE     remove the metric with this value instead
  --repo REPO        repository root (default: the current directory)

examples:
  cvtailor facts metric f-001 --value '40 engineers' --meaning 'engineers who use the platform'
  cvtailor facts metric f-001 --remove '40 engineers'
```

## cvtailor facts skill

```text
usage: cvtailor facts skill [-h] [--basic] [--not-basic] [--evidence ID [ID ...]] [--remove]
                            [--repo REPO]
                            name

Change one skill of the skills list. A skill with neither evidence nor `basic` stays in your
resumes as written, but no edit adds it to one: --basic says you stand behind it without a fact to
show (test design, everyday tools), --evidence ties it to facts that show it. --remove drops a
skill that is wrong, with its mentions in facts. Writes facts.json (backup as for verify).

positional arguments:
  name                  the skill's name or one of its aliases

options:
  -h, --help            show this help message and exit
  --basic               mark it basic: no evidence needed
  --not-basic           drop the basic mark
  --evidence ID [ID ...]
                        fact ids that show the skill
  --remove              remove the skill
  --repo REPO           repository root (default: the current directory)

examples:
  cvtailor facts skill 'Test strategy' --basic
  cvtailor facts skill k6 --evidence f-009
  cvtailor facts skill BrowserStack --remove
```

## cvtailor init

```text
usage: cvtailor init [-h] [--company COMPANY] [--url URL] [--resume RESUME] [--repo REPO]

Manual mode, for when no scripted model call works: start a run without calling the model. The
vacancy text comes on stdin, or from the page with --url. Prints the run folder; `next` drives it.

options:
  -h, --help         show this help message and exit
  --company COMPANY  required unless the --url page names the company
  --url URL          vacancy link: the page is downloaded unless the text is on stdin
  --resume RESUME    skip routing and use this resume id
  --repo REPO        repository root (default: the current directory)

examples:
  pbpaste | cvtailor init --company Acme
  cvtailor init --url https://jobs.example.com/123
```

## cvtailor next

```text
usage: cvtailor next [-h] [--run RUN] [--answer ANSWER] [--from FROM_STEP] [--repo REPO]

Manual mode: advance the current run by its deterministic steps until it needs something, and
print that as one JSON action: ai (write the step's output file from its prompt and input files),
ask_user, say, auth or done. --answer answers a pending question; --from reruns from a step
(extract, route, copy, analyze, tailor, review, apply, comment, letter, report, or revise). Calls
Google. Exit code 1 when the run cannot be loaded.

options:
  -h, --help        show this help message and exit
  --run RUN         run folder under runs/ (default: the current run)
  --answer ANSWER   answer to the pending question: an option number or text
  --from FROM_STEP  rerun from this step
  --repo REPO       repository root (default: the current directory)

examples:
  cvtailor next
  cvtailor next --answer 1
  cvtailor next --from tailor
```

## cvtailor run

```text
usage: cvtailor run [-h] [--company COMPANY] [--url URL] [--resume RESUME] [--run RUN]
                    [--answer ANSWER] [--from FROM_STEP] [--non-interactive] [--why WHY] [--json]
                    [--repo REPO]

Tailor a resume to a vacancy: run the pipeline, calling the model set in config.yaml (ai.executor)
for every AI step, until it needs you. Start a run with --company (vacancy text on stdin) or
--url; without them it continues the current run. It stops on a question (answer with --answer), a
message, a Google sign-in, or the end with the run summary. Calls Google and the model; one call
can take several minutes. Writes the run folder under runs/.

options:
  -h, --help         show this help message and exit
  --company COMPANY  start a new run for this company; vacancy text on stdin
  --url URL          start a new run from a vacancy link (company from the page unless --company)
  --resume RESUME    with --company: skip routing and use this resume id
  --run RUN          continue this run folder (default: the current run)
  --answer ANSWER    answer to the pending question
  --from FROM_STEP   rerun from this step
  --non-interactive  never ask: take the top-ranked option
  --why WHY          with --company/--url: why this company, in the candidate's words (for the
                     letter)
  --json             print the stopping action as one JSON line
  --repo REPO        repository root (default: the current directory)

examples:
  pbpaste | cvtailor run --company Acme
  cvtailor run --url https://jobs.example.com/123 --why 'I use their product every day'
  cvtailor run --answer 2
  cvtailor run --json
```

## cvtailor final

```text
usage: cvtailor final [-h] [--run RUN] [--fix-layout] [--repo REPO] [--keep-layout] [--no-export]

After you accepted or rejected every suggestion in the resume copy and the letter in Google Docs:
check the copy (no suggestions left, numbers backed by facts, no role split across pages) and,
when it is clean, export the resume and the letter to PDF in the company folder. Exit code 0:
clean; 1: something to fix, printed.

options:
  -h, --help     show this help message and exit
  --run RUN      run folder under runs/ (default: the current run)
  --fix-layout   move a role split across two pages to the next page (edits the copy directly)
  --repo REPO    repository root (default: the current directory)
  --keep-layout  export the PDFs even though a role is split across pages
  --no-export    do not export the resume and the cover letter to PDF after a clean check

examples:
  cvtailor final
  cvtailor final --fix-layout
```

## cvtailor letter

```text
usage: cvtailor letter [-h] [--feedback FEEDBACK] [--why WHY] [--short | --full | --max-chars N]
                       [--run RUN] [--no-run] [--json] [--repo REPO]

Rewrite the cover letter of a run (default: the current run) and update its Google Doc.
The letter is first written by `cvtailor run` right after the resume edits; use this command
for changes. Requests accumulate across calls. Calls the model like `cvtailor run`.

Reads: the run folder, facts.json, profile.yaml (motivation, relocation, contacts for the header).
Writes: runs/<run>/letter.json, letter.txt, letter_result.json, summary.txt; the letter Google Doc
(a new document if the old one was edited by hand). Network: Google Drive and Docs, the model.

options:
  -h, --help           show this help message and exit
  --feedback FEEDBACK  what to change, in the candidate's words
  --why WHY            why this company, in the candidate's words: the letter's motivation for
                       this run
  --short              short letter (650-900)
  --full               full letter (1300-1800)
  --max-chars N        hard character limit, e.g. a form field
  --run RUN            run folder (default: the current run)
  --no-run             only save the request; then `cvtailor next --from letter` for manual mode
  --json               print the stopping action as one JSON line
  --repo REPO          repository root (default: the current directory)

lengths (characters with spaces, without the contacts header):
  full   1300-1800, at most 2000 (default)
  short  650-900, at most 1000
  --max-chars N   at most N, for a site with a field limit

examples:
  cvtailor letter --feedback "mention the metrics dashboards, drop the relocation sentence"
  cvtailor letter --why "I use their database every day and want to work on it from the inside"
  cvtailor letter --short
  cvtailor letter --max-chars 900 --json

output: the run summary as text, or with --json one action line as for `cvtailor run`.
exit code: 0 when the command ran (check the action), 1 on a configuration error.
```

## cvtailor revise

```text
usage: cvtailor revise [-h] --feedback FEEDBACK [--run RUN] [--no-run] [--json] [--repo REPO]

Plan and apply a new round of suggestions on the same resume copy (default: the current run).
Accept or reject every suggestion in Google Docs first: the round starts from the copy's current
text, hand edits included. Runs analyze, tailor, the validators, the second-model review, apply,
verify and the comments again. The cover letter is kept: change it with `cvtailor letter`.
Requests accumulate across rounds. Calls the model like `cvtailor run`.

Reads: the run folder, facts.json, the resume copy. Writes: runs/<run>/rounds/<n>/ (the previous
round), new copy.json, analysis.json, plan.json, review.json, verify.json, summary.txt; suggestions
and comments in the copy. Network: Google Drive and Docs, the model, the reviewer.

options:
  -h, --help           show this help message and exit
  --feedback FEEDBACK  what to change in the resume, in the candidate's words
  --run RUN            run folder (default: the current run)
  --no-run             only save the request; then `cvtailor next --from revise` for manual mode
  --json               print the stopping action as one JSON line
  --repo REPO          repository root (default: the current directory)

examples:
  cvtailor revise --feedback "drop the Kubernetes bullet, stress load testing more"
  cvtailor revise --feedback "shorten the summary" --json

output: the run summary as text, or with --json one action line as for `cvtailor run`.
exit code: 0 when the command ran (check the action), 1 on a configuration error.
```

## cvtailor eval

```text
usage: cvtailor eval [-h] {add,run,report,judge,calibrate-judge} ...

Eval set: freeze runs into cases, run steps with other models, compare results, judge the tailor
plans with a second model.

positional arguments:
  {add,run,report,judge,calibrate-judge}
    add                 freeze finished runs into eval cases
    run                 run steps of the eval cases with chosen models and summarize
    report              print the summary of a results folder, optionally against a baseline
    judge               grade every tailor plan of a results folder for the vacancy with a second
                        model; adds judge_* metrics to results.jsonl and summary.md
    calibrate-judge     check the judge on spoiled copies of the plans of a results folder; writes
                        judge-calibration.md

options:
  -h, --help            show this help message and exit
```

## cvtailor eval add

```text
usage: cvtailor eval add [-h] (--from RUNS [RUNS ...] | --vacancy VACANCY) [--company COMPANY]
                         [--class {core,adjacent,far,TODO}] [--resume RESUME] [--no-build]
                         [--set SET] [--name NAME] [--repo REPO]

Copy a finished run into an eval case: the vacancy, the resume copy as the run read it, the resume
summaries for routing, and the run's extract and analyze outputs (reference inputs for later steps).
labels.yaml is drafted from the run: check class, expected_resume and expected_gaps, then set
draft: false. Reads: runs/<run>/. Writes: <set>/<case>/. Network: none.

options:
  -h, --help            show this help message and exit
  --from RUNS [RUNS ...]
                        run folders or names in runs/
  --vacancy VACANCY     a vacancy text file (- for stdin) to add without a run; needs --company
                        and --name; builds the reference extract and analyze with the model
  --company COMPANY     with --vacancy: company name
  --class {core,adjacent,far,TODO}
                        with --vacancy: core | adjacent | far
  --resume RESUME       with --vacancy: base resume id whose snapshot the case uses (default: the
                        most frequent in the set)
  --no-build            with --vacancy: do not call the model yet
  --set SET             eval set folder (default: eval/private, git-ignored)
  --name NAME           case name (default: the run folder name)
  --repo REPO           repository root (default: the current directory)

examples:
  cvtailor eval add --from 2026-11-27_acme
  cvtailor eval add --from runs/a runs/b
  cvtailor eval add --vacancy pm.txt --company Acme --name far-acme-pm --class far
```

## cvtailor eval run

```text
usage: cvtailor eval run [-h] [--set SET] --steps STEPS [STEPS ...] [--models MODELS [MODELS ...]]
                         [--executor {claude,codex,antigravity}] [--repeat REPEAT] [--jobs JOBS]
                         [--cases CASES [CASES ...]] [--baseline BASELINE] [--out OUT]
                         [--repo REPO]

Run each chosen step on every case, once per model and repeat, on the frozen inputs: a step never
sees another step's new output. Uses the scripted model calls and the second reviewer of
config.yaml; nothing touches Google and no edits are applied.

Metrics: extract (must-haves, hooks), route (choice vs expected_resume), analyze (gaps vs
expected_gaps), tailor (ops, dropped by validators, reviewer partial/unsupported, fix rounds),
letter (passed, length, reviewer flags); retries, model time, tokens and cost for all.

Writes: eval/results/<stamp>/results.jsonl, summary.md and one run folder per step run.
Network: the model and the reviewer.

options:
  -h, --help            show this help message and exit
  --set SET             eval set folder (default: eval/private)
  --steps STEPS [STEPS ...]
                        steps to evaluate: extract route analyze tailor letter
  --models MODELS [MODELS ...]
                        models to compare; `default` = the configured one
  --executor {claude,codex,antigravity}
                        run the steps with this tool instead of the configured one
  --repeat REPEAT       runs per case and model (models vary; default 1)
  --jobs JOBS           step runs at a time (default 2)
  --cases CASES [CASES ...]
                        only these case names
  --baseline BASELINE   earlier results folder: show each metric's change
  --out OUT             results folder (default: eval/results/<stamp>)
  --repo REPO           repository root (default: the current directory)

examples:
  cvtailor eval run --steps tailor letter                   # the configured models
  cvtailor eval run --steps tailor --models sonnet opus --repeat 2
  cvtailor eval run --steps extract route --executor codex
  cvtailor eval run --steps tailor --baseline eval/results/2026-11-30_101500

exit code: 0 when every step run finished, 1 otherwise or on a configuration error.
```

## cvtailor eval report

```text
usage: cvtailor eval report [-h] [--baseline BASELINE] results

Print the summary of an `eval run` results folder; with --baseline, the difference to an earlier
one. Reads files only.

positional arguments:
  results              results folder or results.jsonl

options:
  -h, --help           show this help message and exit
  --baseline BASELINE  earlier results folder

examples:
  cvtailor eval report eval/results/2026-12-01
  cvtailor eval report eval/results/2026-12-01 --baseline eval/results/2026-11-30
```

## cvtailor eval judge

```text
usage: cvtailor eval judge [-h] [--judge {codex,claude,antigravity}] [--judge-model JUDGE_MODEL]
                           [--jobs JOBS] [--timeout TIMEOUT] [--repo REPO]
                           results

Grade every tailor plan of an eval results folder with a second model (Codex by default): a 0-3
score and an issue per edit, a 1-5 score per plan. Writes judge.json per run, adds judge_* columns
to results.jsonl and summary.md, prints the token use. One judge call per plan.

positional arguments:
  results               results folder of an `eval run` with the tailor step

options:
  -h, --help            show this help message and exit
  --judge {codex,claude,antigravity}
                        tool that judges (default codex: another family than the default writer)
  --judge-model JUDGE_MODEL
                        model for the judge tool (default: the tool's own)
  --jobs JOBS           judge calls at a time (default 4)
  --timeout TIMEOUT     seconds per judge call (default 120)
  --repo REPO           repository root (default: the current directory)

examples:
  cvtailor eval judge eval/results/2026-12-01
  cvtailor eval judge eval/results/2026-12-01 --judge claude --jobs 2
```

## cvtailor eval calibrate-judge

```text
usage: cvtailor eval calibrate-judge [-h] [--judge {codex,claude,antigravity}]
                                     [--judge-model JUDGE_MODEL] [--jobs JOBS] [--timeout TIMEOUT]
                                     [--repo REPO] [--all-spoils]
                                     results

Check the judge on spoiled copies of the plans: one edit per plan is made vague, loses its
specifics, stuffs keywords, goes off target or changes nothing, and the judge should score it 1 or
less without scoring original edits 0. Writes judge-calibration.jsonl, judge-calibration-
calls.jsonl and judge-calibration.md. Two judge calls per plan; --all-spoils spoils every way that
fits.

positional arguments:
  results               results folder of an `eval run` with the tailor step

options:
  -h, --help            show this help message and exit
  --judge {codex,claude,antigravity}
                        tool that judges (default codex: another family than the default writer)
  --judge-model JUDGE_MODEL
                        model for the judge tool (default: the tool's own)
  --jobs JOBS           judge calls at a time (default 4)
  --timeout TIMEOUT     seconds per judge call (default 120)
  --repo REPO           repository root (default: the current directory)
  --all-spoils          spoil every plan in every way that fits (about 2.5x the calls) instead of
                        one way per plan, rotated

examples:
  cvtailor eval calibrate-judge eval/results/2026-12-01
  cvtailor eval calibrate-judge eval/results/2026-12-01 --all-spoils
```

## cvtailor login

```text
usage: cvtailor login [-h] [--repo REPO]

Sign in to Google in the browser and save token.json (Docs and Drive access). Needs
credentials.json. An app in Testing mode signs you out after 7 days: run it again then.

options:
  -h, --help   show this help message and exit
  --repo REPO  repository root (default: the current directory)

examples:
  cvtailor login
```
