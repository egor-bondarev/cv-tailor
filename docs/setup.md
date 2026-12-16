# Setup

The quick path: create the environment, then let `setup` show one step at a time.

```bash
python3 scripts/bootstrap.py   # finds Python 3.11+, creates .venv, installs cvtailor; safe to run again
source .venv/bin/activate      # puts `cvtailor` on the PATH of this shell
cvtailor setup                 # the next thing to do; run it again after each step
```

`setup` runs the checks of `cvtailor doctor` and stops at the first failing one; each step below is one of those checks, in the same order, and `setup` links to it. With the cv-tailor skill, the agent runs `setup` for you. To do it by hand, follow the steps; `cvtailor doctor` shows where you are.

<a id="setup-python"></a>
## 1. Python and the CLI

`python3 scripts/bootstrap.py` needs only the standard library, so it runs on the Python that comes with macOS. It finds Python 3.11 or newer, creates `.venv`, installs the package with `pip install -e '.[dev]'` and checks that the model command answers. By hand:

```bash
python3.13 -m venv .venv && .venv/bin/pip install -e '.[dev]'
source .venv/bin/activate
cvtailor --version
```

Every command below is written as `cvtailor …`: activate the environment in each new shell, or call `.venv/bin/cvtailor`.

<a id="setup-config"></a>
## 2. config.yaml and the output folder

The tailored copies go into a Google Drive folder you choose; a subfolder per company is created inside. Give its link:

```bash
cvtailor setup folder https://drive.google.com/drive/folders/<id>
```

It creates `config.yaml` from [config.example.yaml](../config.example.yaml) and writes `output_folder_id`. The other settings (limits, models, reviewer) have working defaults; the example explains each.

<a id="setup-model"></a>
## 3. The model tool

`cvtailor run` calls a model command-line tool for every AI step: `ai.executor` in `config.yaml`, `claude` by default (Claude Code), or `codex` or `antigravity`. The tool must be installed and signed in. The second reviewer (`second_reviewer`, `auto` by default) uses Codex when it is installed; without it, edits go unreviewed and the summary says so.

<a id="setup-credentials"></a>
## 4. Google OAuth client

cv-tailor reads and copies your resumes through your own Google Cloud project (free, no billing). Follow [docs/google-setup.md](google-setup.md): create the project, enable the Docs and Drive APIs, set up the consent screen with yourself as a test user, create a **Desktop** OAuth client and save its JSON as `credentials.json` in the repository root.

<a id="setup-token"></a>
## 5. Sign in to Google

```bash
cvtailor login
```

It opens the browser and saves `token.json`. An app in Testing mode signs you out after 7 days; `doctor` then says so, and you run `login` again.

<a id="setup-folder"></a>
## 6. Access to the output folder

Once you are signed in, `doctor` checks that the folder from step 2 is a folder and that you can add files to it. If not, pick another one with `cvtailor setup folder <link>`.

<a id="setup-resumes"></a>
## 7. Resumes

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
## 8. Fact base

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

`facts build` reads your resumes and, with `--extra`, a master CV or LinkedIn export (`.txt`, `.md`, `.pdf`), using [prompts/build_facts.md](../prompts/build_facts.md); you can also give that prompt to any model by hand. Read the report first: it lists conflicts between sources and questions. Only verified facts are ever used. The first change of a day backs the file up. The schema is in [facts.example.json](../facts.example.json).

<a id="setup-profile"></a>
## 9. Profile for the cover letter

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
## 10. Keep private files out of git

```bash
cvtailor setup gitignore [--fix]
```

Credentials, the token, configs, the profile, the facts, runs and the `*.bak-*` backups of them must be git-ignored and untracked; `--fix` adds missing lines to `.gitignore`.

When `cvtailor doctor` shows no `fail`, paste a vacancy into the skill or run `cvtailor run --url <vacancy link>`.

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
