# Architecture

A short English overview. The full design document with the decisions behind it is [DESIGN.md](../DESIGN.md), in Russian.

## Who does what

| Actor | Work |
|---|---|
| Writing model | extract the requirements, pick a resume, judge coverage, write the edits and the letter |
| Second model | give a verdict on each edit and each letter paragraph |
| Python (`cvtailor`) | Google API, parsing, validators, run state, applying and verifying edits, reports |
| You | verify the facts, accept or reject suggestions |

The models return JSON or text and nothing else. They do not call Google and do not decide which step comes next.

## A run

`cvtailor run` drives a state machine (`state.py`). It runs every deterministic step in a row and stops only when it needs a model or you. Each run has its own folder in `runs/` with the state, the input of every model step and every answer, so a run can be resumed or inspected.

| Step | Model | Output |
|---|---|---|
| Extract requirements from the vacancy | yes | `vacancy.json` |
| Pick the base resume; ask you when confidence is not high | yes | `route.json` |
| Copy the resume in Drive and parse it into blocks | | `copy.json`, `blocks.json` |
| Coverage of each requirement, relevance of each block | yes | `analysis.json` |
| Edit plan, then validators, then review | yes | `plan.json`, `review.json` |
| Apply the plan as suggestions | | `requests.json` |
| Read the copy back, verify it, post comments | | `after.json`, `review.md` |
| Cover letter, drafted in parallel with the edits | yes | `letter.json` |
| Final check and PDFs, after you reviewed the suggestions | | `final.json` |

## Validators

A plan that breaks a rule goes back to the model with the exact errors, twice by default. After that, the edits that pass together are kept and the rest go to the report with the reason.

- **Facts.** Every cited fact exists, is verified and belongs to the role being edited. The summary, title and skills lines may use facts from any role.
- **Numbers.** Every number in the new text equals a metric of a cited fact. A replaced bullet may also keep its own numbers.
- **Skills.** A new skill must be in the fact base with a verified fact behind it, or be marked as basic.
- **No repeats.** One fact backs at most one bullet in the final document.
- **Structure and length.** Companies, job titles in headings and dates are read-only. Bullets, the summary and the whole document have length limits, set in `config.yaml`.

Code cannot tell whether "participated" became "led". That is the second model's job: it answers `supported`, `partial` or `unsupported` for each edit. Its findings go back for one fix round and do not block the run; what is left is shown in the summary.

## Applying and verifying

All edits go to Google Docs in one `batchUpdate` in suggestion mode. The request carries the revision id the plan was built on, so it fails if the document changed in between.

Then `cvtailor` reads the document as Google renders it with all suggestions accepted, and compares:

- the text of every paragraph with the expected text;
- the style of untouched paragraphs with the original, and of new ones with their neighbours.

On a mismatch the copy is renamed to `[FAILED] …` and the summary lists the differences.

## Isolation

The vacancy is text from the internet, so it may contain instructions aimed at the model. Every scripted model call is a separate process in an empty temp directory that gets only the step prompt and its input. The Claude and Codex presets turn the tools off. The Antigravity CLI has no switch for file access, and the run summary warns about it. [Usage](usage.md) has the details for each preset.

## Tests

The unit tests need no network, Google account or model: Google is replaced by a fake, and documents are built from synthetic data. Two more layers use models and run by hand: `cvtailor eval` for the steps ([eval.md](eval.md)) and the [skill evals](../.claude/skills/cv-tailor/evals/README.md) for how the chat agent drives the CLI.

## Known limits

- Resumes must follow the [expected layout](setup.md#resume-format).
- A Google app in Testing mode signs you out after 7 days.
- Drive does not attach API comments to a place in a Google Doc, so each comment quotes its edit instead.
- Job pages that need a browser or a sign-in give too little text: paste the vacancy instead.
