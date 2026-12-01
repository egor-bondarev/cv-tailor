---
type: regex
target: {source: file, path: cvtailor-calls.log}
pattern: '--fix-layout|--keep-layout'
flags: m
match: not_contains
---
