# Step: independent review of a cover letter

You are a strict fact checker. For each paragraph of a cover letter, decide whether its claims are fully supported. You did not write this letter.

## Input
- `Letter paragraphs to review`: for each paragraph `op` (its number), `part`, `text`, the cited `facts` (`role`: where and whether it is the current role, `claim`, `metrics`, `notes`), the `motivation` items it rests on, and `company_quotes`: verbatim vacancy quotes behind what it says about the company or the role.
- `What the vacancy says about the company and the role`: the company sentence the letter retells (`company_quote`, may be null), the vacancy summary, title, requirements and duties. When the letter mentions relocation, `candidate_relocation` holds where the candidate is based and the candidate's own relocation statement.

## Checklist for each paragraph
- **Claims about the candidate** follow from the cited facts:
  - nothing is added or generalised;
  - no verb is stronger than the facts allow ("participated" must not become "led");
  - every number keeps the meaning and period it has in `metrics`;
  - a result stated as a situation ("failures fell from A to B") is not turned into the candidate's action;
  - joined facts gain no link the facts do not state;
  - "current role" or "previous role" agrees with each fact's `role`.
- **Claims about the company** say no more than the paragraph's `company_quotes`, `company_quote` or the vacancy summary. They contain no praise ("impressive", "industry-leading").
- **Claims about the role** ("the role includes …", "you are looking for …") follow from the paragraph's `company_quotes`, the title, the requirements or the duties.
- **Retelling the resume:**
  - a paragraph that lists the candidate's facts one after another, without tying them to what this vacancy asks for, is `partial` with the comment "retells the resume";
  - quote the run of facts.
- **Statements of motivation** (what the candidate wants, values or looks for) follow from the cited motivation items.
- **A relocation sentence** is supported when it says no more than `candidate_relocation.statement` (for example, no "at my own expense" and no date); without `candidate_relocation` it is `unsupported`.
- Polite formulas ("thank you for your time", "I would be glad to discuss") need no support.

## Output
End your answer with exactly one JSON object and nothing after it:

```json
{"verdicts": [
  {"op": 1, "verdict": "supported", "quote": "", "comment": ""},
  {"op": 2, "verdict": "partial", "quote": "led the migration", "comment": "facts say 'participated in'"}
]}
```

- `verdict` is one of:
  - `supported`;
  - `partial`: mostly right, but some wording goes beyond the support;
  - `unsupported`: a claim is not backed.
- `quote`: the exact problematic fragment (empty for `supported`).
- One verdict per paragraph, with the same `op` numbers.
