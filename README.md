# cv-tailor

[![tests](https://github.com/egor-bondarev/cv-tailor/actions/workflows/tests.yml/badge.svg)](https://github.com/egor-bondarev/cv-tailor/actions/workflows/tests.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Tailor your resume to a job posting without making things up.

Paste a vacancy into a chat with an AI agent. `cv-tailor` picks the best of your base resumes, copies it in Google Drive and edits the copy as **Google Docs suggestions**, which you accept or reject one by one. Every edit cites facts you verified, and code checks the citations and numbers, not the model. A cover letter built from the same facts lands next to the copy.

![A suggested bullet in Google Docs, next to its comment with the requirement, the fact and the reviewer's verdict](docs/images/suggestion.png)

*A suggested bullet (green) and its review comment. The candidate is fictional.*

## One edit, end to end

| Step | Example from the picture |
|---|---|
| Requirement in the vacancy | must have: CI/CD pipelines (GitLab CI) |
| Verified fact `f-013` | Wrote GitLab CI templates for test jobs (Docker images, caching, reports) reused by 15 repositories. |
| Checks in code | the fact is verified and belongs to this job; "15" matches a metric of the fact; the bullet fits the length limit |
| Second model | `supported` |
| Result | a new bullet in the copy, as a suggestion with a comment |

If the model writes a number the cited fact does not have, the edit goes back with the error. If it is still wrong after the retries, it is dropped and listed in the report.

## How it works

```mermaid
flowchart TD
    V[Job posting] --> E[AI: extract requirements]
    E --> R[AI: pick a base resume]
    R --> C[Python: copy it in Drive, parse into blocks]
    C --> A[AI: coverage and relevance]
    A --> T[AI: edit plan]
    T --> K{Python: validators}
    K -- errors --> T
    K -- ok --> S{Second model: review each edit}
    S -- findings --> T
    S -- reviewed --> W[Python: apply as suggestions, verify text and styles]
    A --> L[AI: cover letter, same checks and review]
    W --> U[You: accept or reject in Google Docs]
    L --> U
    U --> F[Python: final check, PDFs]
```

The model works only where language understanding is needed. Google API calls, parsing, validation, verification and the order of steps are plain Python.

## Engineering highlights

- **Facts are enforced by code.** Each edit cites fact ids. Validators check that every fact is verified, belongs to the same job and backs each number in the new text.
- **Writer and reviewer are separate models.** By default Claude writes and Codex reviews. Findings go back for one fix round; what remains is shown to you.
- **Edits are verified after they are applied.** The tool reads Google's own "all suggestions accepted" preview back and compares text and styles paragraph by paragraph. Your original resume is never modified.
- **Job postings are untrusted input.** Claude and Codex steps run in an empty temp directory with their tools off, so a prompt injection in a posting cannot read your files. [What each preset can do](docs/usage.md).
- **Model and prompt changes are measured.** `cvtailor eval` runs single steps on frozen inputs, and an LLM judge is itself checked on deliberately spoiled plans.
- **Agent-agnostic.** The chat front end needs only a shell: Claude Code, Codex or Antigravity.

More in [docs/architecture.md](docs/architecture.md).

## Eval results

The [public eval set](eval/public/README.md) has a fictional QA candidate and 12 fictional vacancies: 4 close to the profile, 4 adjacent, 4 far from it. One run on 1–2 December 2026, with Claude Opus writing the edits and Codex reviewing and judging:

| Metric | Result |
|---|---|
| Edits planned | 42 over 12 vacancies |
| Reviewer verdict, after at most one fix round | 40 supported, 2 partial, 0 unsupported |
| Time per edit plan, review included | 59 s on average |
| Judge calibration | 8 of 8 deliberately spoiled edits scored low |

This is a small set and a single run, so treat it as a regression check, not a benchmark. The other steps and the method are in [docs/eval.md](docs/eval.md).

## Quick start

You need Python 3.11+, [Claude Code](https://claude.com/claude-code) or another supported agent CLI, and a Google account with your resumes in Google Docs. [Codex CLI](https://github.com/openai/codex) is optional, for the second-model review.

```bash
git clone https://github.com/egor-bondarev/cv-tailor.git && cd cv-tailor
python3 scripts/bootstrap.py     # creates .venv and installs the CLI
source .venv/bin/activate
cvtailor setup                   # shows the next setup step; run it again after each one
```

`setup` walks you through the Google sign-in, your resumes and the fact base. The fact base takes the longest, because you review every fact yourself. Then open your agent in the repository and paste a vacancy, or run it from the terminal:

```bash
cvtailor run --url https://jobs.example.com/123   # tailor the resume and write the letter
cvtailor revise --feedback "stress load testing"  # another round of suggestions
cvtailor final                                    # check the result and export PDFs
```

Resumes must follow a [simple heading layout](docs/setup.md#resume-format); other layouts are reported, not guessed.

## Privacy

- Your resumes, facts, configs, runs and Google tokens stay in git-ignored local files. `cvtailor setup gitignore` checks that.
- The job posting, resume blocks and verified facts are sent to the model tools you configure (Anthropic, OpenAI or Google). Keep `facts.json` free of personal data.
- Contacts from `profile.yaml` are never sent to a model: Python writes them into the letter. Your motivation items and base city are sent.
- `credentials.json` and `token.json` give access to your whole Drive. Keep them local; you can revoke access in your [Google account](https://myaccount.google.com/permissions).

## Documentation

| | |
|---|---|
| [Setup](docs/setup.md) | every setup step by hand, resume layout, fact base, profile |
| [Google setup](docs/google-setup.md) | Google Cloud project and OAuth client |
| [Usage](docs/usage.md) | agents, models, cover letter, revisions, final check |
| [Command reference](docs/cli.md) | every command and flag |
| [Architecture](docs/architecture.md) | pipeline, validators, isolation, known limits |
| [Eval](docs/eval.md) | metrics, judge, adding cases |
| [DESIGN.md](DESIGN.md) | the full design document (in Russian) |

## Development

```bash
source .venv/bin/activate
pytest          # no network, Google account or model needed
```

The code is in `src/cvtailor/`, the step prompts in `prompts/`, the public eval set in `eval/public/`.

## License

[MIT](LICENSE)
