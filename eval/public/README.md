# Public eval set

A fictional candidate and fictional vacancies, so the eval can run without anyone's real resume. All names, companies and contacts here are made up; any match with a real company is a coincidence.

- `candidate/`: Mira Santos, a QA engineer with 11 years of experience.
  - `resumes.yaml` and `resumes/<id>.txt`: three base resumes, `senior-sdet`, `qa-platform` and `qa-lead`. One paragraph per line: `TITLE:`, `SUBTITLE:`, `#` sections, `##` companies, `###` roles, `- ` bullets.
  - `facts.json`: the verified facts. A few facts are in no resume on purpose, so tailoring has something to add.
  - `profile.yaml`: contacts and motivation for the cover letter.
- `<case>/`: one vacancy each, 4 `core`, 4 `adjacent`, 4 `far`, with reference `extract` and `analyze` outputs and `labels.yaml`.

```bash
cvtailor eval run --set eval/public --steps route analyze tailor letter
cvtailor eval add --set eval/public --vacancy new.txt --company Acme --name adj-acme-sre --class adjacent --resume qa-platform
```

After changing a resume text, rebuild the cases that use it (delete the case and add it again): the case keeps the snapshot from the time it was added.
