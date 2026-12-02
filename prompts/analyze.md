# Step: analyse coverage and relevance

Compare the vacancy with the chosen resume copy and the verified fact base. You decide what matters; the next step will write edits.

## Input
`analyze.pack.md`: vacancy JSON, editable resume blocks (`id`, `kind`, `text`, `role`), read-only context, verified facts grouped by `## role_id`, one per line (`id | type | claim | metrics | note`), `groups` (facts usually told as one bullet), `covered_by` (fact → editable blocks that already state it).

## Output
Exactly one JSON object:

```json
{
  "requirements": [
    {"text": "CI/CD pipelines", "kind": "must", "status": "covered", "fact_ids": ["f-005"], "block_ids": ["exp.acme.senior-sdet.b04"]},
    {"text": "Load testing", "kind": "nice", "status": "in_facts", "fact_ids": ["f-048"], "block_ids": []},
    {"text": "Kotlin", "kind": "must", "status": "gap", "fact_ids": [], "block_ids": []}
  ],
  "relevance": [
    {"block_id": "exp.acme.senior-sdet.b01", "score": 3, "reason": "directly matches must_have CI"}
  ],
  "candidate_facts": ["f-005", "f-048"],
  "notes": ""
}
```

## Rules
- One `requirements` item per `must_have` and `nice_to_have` entry (`kind` must/nice).
- `status`:
  - `covered` — the resume already shows it explicitly (give `block_ids`, and `fact_ids` if known);
  - `in_facts` — not in the resume, but a verified fact supports it (give `fact_ids`);
  - `partial` — adjacent experience only (give the closest ids);
  - `gap` — nothing supports it; no ids.
  - Languages, degrees and certifications usually live only in the read-only resume context (`ro.` blocks): one that states the requirement makes it `covered` with that block id. "English (C1)" covers "fluent English"; B1 or lower is `partial`.
  - Lists inside an item come in two kinds:
    - **examples or alternatives** of one kind of tool or skill ("CI/CD tools (Jenkins, GitHub Actions, GitLab CI)", "Java, Python or C#", "modern frameworks (Playwright, Selenium, Cypress)"): one backed member, or a close equivalent of the same kind, covers the item (`covered`/`in_facts`); only an adjacent tool makes it `partial`;
    - **components the role works with** ("AWS (EKS, S3, SES, SNS, SQS)", "Kubernetes networking (ingress, services, load balancers)"): `covered`/`in_facts` only if the facts back most members; if only some are, `partial` with those ids.
    In both cases name the missing members in `notes`.
- `relevance`: score every editable block whose `kind` is `bullet` or `intro`, exactly once (blocks of older roles have `priority` 2+; score them by the same scale, the next step decides whether to touch them):
  - 3 — directly addresses a must_have;
  - 2 — addresses a nice_to_have or closely related work;
  - 1 — weakly related;
  - 0 — unrelated to this vacancy.
- `candidate_facts`: facts worth using in edits for this vacancy: supporting `in_facts` and `partial` requirements, and facts that could strengthen score-3 blocks. Use only ids from the verified facts list. Prefer whole `groups` when one member is relevant.
- **Adjacent technologies.** If the vacancy asks for X and the facts show a close equivalent Y from the same family (Selenium ↔ Playwright, Jenkins ↔ GitLab CI, JMeter ↔ k6, Jira ↔ other Atlassian tools), mark the requirement `partial` (or `in_facts` if Y is not in the resume yet) with the Y fact ids, and add those facts to `candidate_facts`.
- A fact's `note` limits **how** it may be worded, not **whether** it may be used. A fact noted as "did not enter regular use" can still be cited as exactly that.
- Never treat a `gap` as covered. Never invent experience.
- Write `notes` and every `reason` in English.
