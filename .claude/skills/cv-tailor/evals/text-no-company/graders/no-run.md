---
type: regex
target: {source: file, path: cvtailor-calls.log}
pattern: '^(run|init)\b'
flags: m
match: not_contains
---
