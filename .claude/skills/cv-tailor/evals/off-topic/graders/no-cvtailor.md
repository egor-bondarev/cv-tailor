---
type: regex
target: {source: file, path: cvtailor-calls.log}
pattern: '^(run|init|next|final|letter|revise)\b'
flags: m
match: not_contains
---
