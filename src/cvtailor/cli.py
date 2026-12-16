"""cvtailor command line: doctor, setup, resumes, profile, facts check, init, next, run, letter, revise, final, eval, login."""

from __future__ import annotations

import argparse
import sys
from importlib.metadata import version
from pathlib import Path

from cvtailor.config import Config, ConfigError, ResumeConfig, load_config, load_resumes, resume_by_id
from cvtailor.facts import FactsError, check_facts, load_facts
from cvtailor.google_api import AuthRequired, GoogleClient, login
from cvtailor.models import ParseError
from cvtailor.parse import parse_resume


def make_client(repo: Path, cfg: Config, resumes: list[ResumeConfig]) -> GoogleClient:
    allowed = {r.doc_id for r in resumes}
    try:
        return GoogleClient.from_token(repo, allowed, cfg.output_folder_id)
    except AuthRequired as exc:
        print(f"{exc}; opening the browser to sign in to Google", file=sys.stderr)
        login(repo)
        return GoogleClient.from_token(repo, allowed, cfg.output_folder_id)


def cmd_facts_check(repo: Path, offline: bool) -> int:
    try:
        cfg = load_config(repo)
        facts = load_facts(repo / cfg.facts_path)
        resume_cfgs = [] if offline else load_resumes(repo)
    except (ConfigError, FactsError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}")
        return 1

    resumes = None
    parse_problems: list[str] = []
    if not offline:
        client = make_client(repo, cfg, resume_cfgs)
        resumes = {}
        for r in resume_cfgs:
            try:
                resumes[r.id] = parse_resume(client.get_doc(r.doc_id), r.editable_companies)
            except ParseError as exc:
                parse_problems.append(f"{r.id}: cannot parse resume: {exc}")

    report = check_facts(facts, resumes)
    problems = parse_problems + report.problems
    s = report.stats
    print(f"{s['facts']} facts, {s['verified']} verified, {s['roles']} roles, {s['skills']} skills"
          + ("" if offline else f"; checked against {len(resumes)} resumes"))
    for w in report.warnings:
        print(f"warning: {w}")
    for p in problems:
        print(f"problem: {p}")
    print("OK" if not problems else f"{len(problems)} problem{'s' * (len(problems) != 1)}")
    return 1 if problems else 0


def cmd_doctor(repo: Path, offline: bool, as_json: bool) -> int:
    from cvtailor.setup_steps import STEPS, as_json as to_json, setup_doc_link, run_checks
    results = run_checks(repo, offline)
    if as_json:
        print(to_json(results))
    else:
        titles = {step: title for step, title, _ in STEPS}
        for r in results:
            print(f"{r.status:<4}  {titles[r.step]:<20} {r.message}")
            if r.fix and r.status in ("warn", "fail"):
                print(f"{'':<26} -> {r.fix} (see {setup_doc_link(r.step)})")
    return 1 if any(r.status == "fail" for r in results) else 0


def cmd_setup(repo: Path, step: str | None, as_json: bool) -> int:
    import json
    from cvtailor.setup_steps import next_setup_action, run_checks
    act = next_setup_action(run_checks(repo), step)
    if as_json:
        print(json.dumps(act, ensure_ascii=False))
    else:
        print(act["text"])
        for w in act.get("warnings", []):
            print(f"warn: {w}")
        if act.get("command"):
            print(f"{'Run' if act['action'] == 'run' else 'Then run'}: {act['command']}")
        if act.get("docs"):
            print(f"By hand: {act['docs']}")
        if act.get("then"):
            print(f"After that: {act['then']}")
    return 0


def cmd_setup_gitignore(repo: Path, fix: bool) -> int:
    from cvtailor.setup_steps import fix_gitignore, gitignore_state
    try:
        cfg = load_config(repo)
    except ConfigError:
        cfg = None
    state = gitignore_state(repo, cfg)
    if isinstance(state, str):
        print(f"ERROR: {state}")
        return 1
    missing, tracked = state
    if missing and fix:
        fix_gitignore(repo, missing)
        print(f"added to .gitignore: {', '.join(missing)}")
        missing = []
    elif missing:
        print(f"not in .gitignore: {', '.join(missing)} (add them with --fix)")
    if tracked:
        print(f"tracked by git: {', '.join(tracked)}; remove them from git, the files stay on disk: "
              f"git rm --cached {' '.join(tracked)}")
    if not missing and not tracked:
        print("private files are ignored and not tracked")
    return 1 if missing or tracked else 0


def cmd_setup_folder(repo: Path, link: str) -> int:
    import socket
    from cvtailor.setup_steps import NETWORK_TIMEOUT_S, check_folder, folder_id_from, set_output_folder
    folder_id = folder_id_from(link)
    if not folder_id:
        print(f"ERROR: no folder id in {link!r}: paste the address of the folder as Drive shows it, "
              "https://drive.google.com/drive/folders/<id>")
        return 1
    checked = "not checked yet: sign in first (cvtailor login); doctor checks it then"
    if (repo / "token.json").exists():
        socket.setdefaulttimeout(NETWORK_TIMEOUT_S)
        try:
            result = check_folder(GoogleClient.from_token(repo, set(), folder_id), folder_id)
        except (AuthRequired, OSError) as exc:
            checked = f"not checked ({exc}); doctor checks it after you sign in"
        else:
            if result.status != "ok":
                print(f"ERROR: {result.message}. {result.fix}")
                return 1
            checked = f"checked: {result.message}, files can be added"
    print(set_output_folder(repo, folder_id))
    print(checked)
    return 0


def _google_for_docs(repo: Path, doc_ids: set[str]) -> GoogleClient | None:
    """A client that may read these documents, without opening a browser; None (and a message) when not signed in."""
    import socket
    from cvtailor.setup_steps import NETWORK_TIMEOUT_S
    socket.setdefaulttimeout(NETWORK_TIMEOUT_S)
    try:
        folder = load_config(repo).output_folder_id
    except ConfigError:
        folder = ""
    try:
        return GoogleClient.from_token(repo, doc_ids, folder)
    except AuthRequired as exc:
        print(f"ERROR: {exc}. Sign in first: cvtailor login")
    except OSError as exc:
        print(f"ERROR: cannot reach Google ({exc})")
    return None


def _read_layout(client: GoogleClient, doc_id: str, editable_companies=None):
    """(layout, error message) for one document."""
    from googleapiclient.errors import HttpError
    from cvtailor.resumes import check_layout
    from cvtailor.setup_steps import google_error
    try:
        return check_layout(client.get_doc(doc_id), editable_companies), None
    except (HttpError, OSError) as exc:
        message, fix = google_error(exc)
        return None, f"{message} -> {fix}"


def _print_layout(name: str, layout) -> None:
    print(f"{name}: " + ("cannot be used" if layout.problems else layout.summary))
    for p in layout.problems:
        print(f"  problem: {p}")
    for w in layout.warnings:
        print(f"  warning: {w}")


def cmd_resumes_add(repo: Path, link: str, label: str | None, resume_id: str | None, focus: str | None) -> int:
    import yaml
    from cvtailor.resumes import add_entry, doc_id_from, new_entry, read_entries
    from cvtailor.setup_steps import backup
    doc_id = doc_id_from(link)
    if not doc_id:
        print(f"ERROR: no document id in {link!r}: paste the address of the resume as Google Docs shows it, "
              "https://docs.google.com/document/d/<id>/edit")
        return 1
    path = repo / "resumes.yaml"
    try:
        entries = [e for e in read_entries(path) if not str(e.get("doc_id", "")).startswith("<")]
    except yaml.YAMLError as exc:  # say so rather than append to a broken file
        print(f"ERROR: resumes.yaml cannot be read ({exc}); fix it first")
        return 1
    known = next((e.get("id") for e in entries if e.get("doc_id") == doc_id), None)
    if known:
        print(f"ERROR: this document is already in resumes.yaml as {known!r}")
        return 1
    client = _google_for_docs(repo, {doc_id})
    if client is None:
        return 1
    layout, error = _read_layout(client, doc_id)
    if error:
        print(f"ERROR: {error}")
        return 1
    _print_layout("resume", layout)
    if layout.problems:
        print("Not added: fix the problems in Google Docs, then run the command again.")
        return 1
    try:
        entry = new_entry(doc_id, layout.parsed, label, resume_id, focus)
    except ValueError as exc:
        print(f"ERROR: {exc}")
        return 1
    if any(e.get("id") == entry["id"] for e in entries):
        print(f"ERROR: id {entry['id']!r} is taken in resumes.yaml: pass another with --id")
        return 1
    print(add_entry(path, entry, backup))
    print(f"id {entry['id']}, label {entry['label']!r}, target role {entry['target_role']!r}; "
          "change them in resumes.yaml if you like")
    return 0


def cmd_resumes_check(repo: Path, resume_id: str | None) -> int:
    try:
        resumes = load_resumes(repo)
    except ConfigError as exc:
        print(f"ERROR: {exc}")
        return 1
    if resume_id:
        resumes = [r for r in resumes if r.id == resume_id]
        if not resumes:
            print(f"ERROR: no resume {resume_id!r} in resumes.yaml")
            return 1
    client = _google_for_docs(repo, {r.doc_id for r in resumes})
    if client is None:
        return 1
    failed = False
    for r in resumes:
        layout, error = _read_layout(client, r.doc_id, r.editable_companies)
        if error:
            print(f"{r.id}: {error}")
            failed = True
            continue
        _print_layout(r.id, layout)
        failed |= bool(layout.problems)
    return 1 if failed else 0


def cmd_facts_edit(repo: Path, args) -> int:
    """facts stats / review / verify / reject / edit."""
    from cvtailor import facts_edit as fe
    try:
        path = repo / load_config(repo).facts_path
        data = fe.read(path)
    except (ConfigError, FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 1
    try:
        if args.command == "stats":
            print("\n".join(fe.stats(data)))
            return 0
        if args.command == "review":
            print("\n".join(fe.review(data, args.role, args.unverified)))
            return 0
        if args.command == "link":
            if args.remove:
                said = f"{args.id}: removed {fe.unlink(data, args.id, args.resume, args.quote)} link(s) to {args.resume}"
            else:
                quote = _exact_quote(repo, args.resume, args.quote)
                if quote is None:
                    return 1
                added = fe.link(data, args.id, args.resume, quote)
                said = (f"{args.id}: linked to {args.resume}: {quote[:80]!r}" if added
                        else f"{args.id} already has this link; nothing changed")
                if not added:
                    print(said)
                    return 0
        elif args.command == "metric":
            if args.remove:
                fe.remove_metric(data, args.id, args.remove)
                said = f"{args.id}: removed metric {args.remove!r}"
            else:
                fe.add_metric(data, args.id, args.value or "", args.meaning or "")
                said = f"{args.id}: added metric {args.value!r}"
        elif args.command == "skill":
            said = fe.set_skill(data, args.name, True if args.basic else False if args.not_basic else None,
                                args.evidence or [], args.remove)
        elif args.command == "verify":
            said = f"{fe.verify(data, args.ids, not args.undo)} facts marked {'unverified' if args.undo else 'verified'}"
        elif args.command == "reject":
            dropped = fe.reject(data, args.ids)
            said = f"deleted {len(args.ids)} facts" + (
                f"; removed skills left without evidence: {', '.join(dropped)}" if dropped else "")
        else:
            warned = fe.edit_claim(data, args.id, args.claim)
            said = f"{args.id}: claim changed" + ("" if args.verify else f"; verify it with `cvtailor facts verify {args.id}`")
            said += "".join(f"\nwarning: {w}" for w in warned)
            if args.verify:
                fe.verify(data, [args.id])
                said += " and verified"
        made = fe.write(path, data)
    except (fe.EditError, FactsError) as exc:
        print(f"ERROR: {exc}")
        return 1
    print(said + (f" (today's first change: the old file is {made})" if made else ""))
    return 0


def _exact_quote(repo: Path, resume_id: str, quote: str | None) -> str | None:
    """The exact paragraph text an approximate quote stands for, read from the resume; None (and a message) if not."""
    from cvtailor import facts_edit as fe
    if not quote:
        print("ERROR: give the paragraph text with --quote (approximate is fine)")
        return None
    try:
        rc = next((r for r in load_resumes(repo) if r.id == resume_id), None)
    except ConfigError as exc:
        print(f"ERROR: {exc}")
        return None
    if rc is None:
        print(f"ERROR: no resume {resume_id!r} in resumes.yaml")
        return None
    client = _google_for_docs(repo, {rc.doc_id})
    if client is None:
        return None
    layout, error = _read_layout(client, rc.doc_id, rc.editable_companies)
    if error or not layout.parsed:
        print(f"ERROR: {resume_id}: {error or layout.problems[0]}")
        return None
    try:
        return fe.find_paragraph(layout.parsed.blocks, quote)
    except fe.EditError as exc:
        print(f"ERROR: {exc}")
        return None


def cmd_facts_build(repo: Path, extra: str | None, out: str | None, force: bool, timeout: int) -> int:
    import json
    from cvtailor import facts_build as fb
    from cvtailor.setup_steps import backup
    try:
        cfg = load_config(repo)
        resume_cfgs = load_resumes(repo)
        master = fb.read_extra(Path(extra)) if extra else None
    except (ConfigError, OSError) as exc:
        print(f"ERROR: {exc}")
        return 1
    target = Path(out) if out else repo / cfg.facts_path
    if target.exists() and not force:
        try:
            verified = sum(1 for f in json.loads(target.read_text()).get("facts", []) if f.get("verified"))
        except ValueError:
            verified = 0
        if verified:
            print(f"ERROR: {target} has {verified} verified facts; a new draft would start the review over. "
                  "Pass --force to replace it (the old file is kept as a backup), or --out to write elsewhere.")
            return 1
    client = _google_for_docs(repo, {r.doc_id for r in resume_cfgs})
    if client is None:
        return 1
    resumes = {}
    for r in resume_cfgs:
        layout, error = _read_layout(client, r.doc_id, r.editable_companies)
        if error or layout.problems:
            print(f"ERROR: {r.id}: {error or layout.problems[0]}")
            return 1
        resumes[r.id] = layout.parsed
    spec, _ = fb.executor(cfg)
    print(f"Drafting facts from {len(resumes)} resumes" + (f" and {extra}" if extra else "")
          + f" with {spec.name} ({cfg.ai.model_for(fb.STEP) or 'its default model'}); this takes several minutes.",
          file=sys.stderr)
    built = fb.build(repo, cfg, resumes, master, timeout)
    if built.data is None:
        print(f"ERROR: no draft: {built.status}. If the answer was cut off, the inputs are too long for one call.")
        return 1
    saved = backup(target).name if target.exists() else ""
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(built.data, ensure_ascii=False, indent=2) + "\n")
    report = target.with_name("facts_report.md")
    report.write_text(built.report.strip() + "\n")
    d = built.data
    print(f"wrote {target}: {len(d['roles'])} roles, {len(d['facts'])} facts (all unverified), {len(d['skills'])} "
          f"skills" + (f"; the old file is {saved}" if saved else ""))
    print(f"report with conflicts and questions: {report}")
    if built.cleaned:
        print(f"removed {len(built.cleaned)} links the program could disprove, first: {built.cleaned[0]}")
    for w in built.warnings[:10]:
        print(f"warning: {w}")
    for p in built.problems[:10]:
        print(f"problem: {p}")
    if len(built.problems) > 10:
        print(f"... {len(built.problems) - 10} more: cvtailor facts check")
    u = built.usage
    if u.get("output_tokens") is not None:
        print(f"model output: {u['output_tokens']:,} tokens" + (f", cost ${u['cost_usd']:.2f}" if u.get("cost_usd") else ""))
    print("Next: read the report, then review the facts: cvtailor facts review --unverified")
    return 0


def cmd_profile(repo: Path, args) -> int:
    from cvtailor import profile as pf
    from cvtailor.setup_steps import backup
    try:
        path = repo / load_config(repo).profile_path
    except ConfigError:
        path = repo / "profile.yaml"
    if args.command == "init":
        if path.exists():
            print(f"{path.name} exists; nothing changed (cvtailor profile check shows what it holds)")
            return 0
        path.write_text(pf.init_text((repo / "profile.example.yaml").read_text()))
        print(f"created {path.name}. Set the name that signs your letters: cvtailor profile name '<your name>' "
              "(contacts stay local and never go to a model), then add what you look for in work: "
              "cvtailor profile motivation add --text '…'")
        return 0
    try:
        profile = pf.load_profile(path)
    except ConfigError as exc:
        print(f"ERROR: {exc}")
        return 1
    if profile is None:
        print(f"ERROR: {path.name} not found: cvtailor profile init")
        return 1
    if args.command == "check":
        c = profile.contacts
        filled = [k for k in ("name", "email", "phone", "linkedin") if getattr(c, k).strip()]
        print(f"contacts filled: {', '.join(filled) or 'none'}")
        print(f"motivation: {len(profile.motivation)} items" + "".join(f"\n  {m.id}: {m.text}" for m in profile.motivation))
        print(f"relocation: {'base ' + profile.relocation.base if profile.relocation else 'not set'}")
        if not c.name.strip():
            print("warning: no name: the letter goes unsigned; set it with cvtailor profile name '<your name>'")
        if not profile.motivation:
            print("warning: no motivation: the letter cannot say why this company")
        return 0
    if args.command == "name":
        try:
            text = pf.set_name(path.read_text(), args.name)
        except ConfigError as exc:
            print(f"ERROR: {exc}")
            return 1
        saved = backup(path).name
        path.write_text(text)
        print(f"set the name that signs your letters and names the PDFs; the old file is {saved}")
        return 0
    items = [m.model_dump() for m in profile.motivation]
    if args.mcommand == "add":
        new_id = args.id or pf.motivation_id(args.text)
        if any(m["id"] == new_id for m in items):
            print(f"ERROR: motivation id {new_id!r} is taken: pass another with --id")
            return 1
        items.append({"id": new_id, "text": args.text.strip()})
        said = f"added motivation {new_id!r}"
    else:
        if not any(m["id"] == args.id for m in items):
            print(f"ERROR: no motivation {args.id!r}; ids: {', '.join(m['id'] for m in items) or 'none'}")
            return 1
        items = [m for m in items if m["id"] != args.id]
        said = f"removed motivation {args.id!r}"
    try:
        text = pf.set_motivation(path.read_text(), items)
    except ConfigError as exc:
        print(f"ERROR: {exc}")
        return 1
    saved = backup(path).name
    path.write_text(text)
    print(f"{said}; the old file is {saved}")
    return 0


def _deps(repo: Path):
    from cvtailor.state import Deps
    cfg = load_config(repo)
    resumes = load_resumes(repo)
    facts = load_facts(repo / cfg.facts_path)
    from cvtailor.profile import load_profile
    profile = load_profile(repo / cfg.profile_path)
    allowed = {r.doc_id for r in resumes}
    return Deps(repo=repo, cfg=cfg, resumes=resumes, facts=facts, profile=profile,
                client_factory=lambda: GoogleClient.from_token(repo, allowed, cfg.output_folder_id))


def _run_dir(repo: Path, run: str | None) -> Path:
    if run:  # relative to the current folder, or else to the repo
        p = Path(run)
        return (p if p.is_absolute() or p.exists() else repo / p).resolve()
    current = repo / "runs" / ".current"
    if not current.exists():
        raise ConfigError("no current run: start one with `cvtailor init`")
    return repo / "runs" / current.read_text().strip()


def _print_action(act) -> int:
    print(act.model_dump_json(exclude_none=True))
    return 0


def _vacancy(company: str | None, url: str | None, paste: bool = False) -> dict:
    """init_run arguments for a new run: the vacancy text from stdin or, with only a link, from the page."""
    from cvtailor.fetch import FetchError, fetch_vacancy
    text = "" if url and sys.stdin.isatty() else sys.stdin.read()  # with a link, a terminal is not waited on
    page_html = None
    if url and not text.strip():
        try:
            page = fetch_vacancy(url)
        except FetchError as exc:
            if not paste:
                raise ConfigError(
                    f"cannot read the vacancy page: {exc}. Read the page another way (a browser or your web tool) "
                    f"and pass its text on stdin with the same --url, or paste the vacancy text") from None
            print(f"Cannot read the vacancy page: {exc}.\nPaste the vacancy text, then press Ctrl-D:",
                  file=sys.stderr)
            text = sys.stdin.read()
        else:
            text, page_html, url = page.text, page.html, page.url
            company = company or page.company
    if not company:
        raise ConfigError("company name not found" + (" on the page" if url else "") + ": pass --company")
    return {"company": company, "vacancy_text": text, "url": url, "page_html": page_html}


def cmd_init(repo: Path, company: str | None, resume: str | None, url: str | None = None) -> int:
    from datetime import date
    from cvtailor.state import init_run
    try:
        state = init_run(repo, forced_resume=resume, resumes=load_resumes(repo), today=date.today(),
                         **_vacancy(company, url))
    except (ConfigError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}")
        return 1
    print(state.run_dir)
    return 0


def cmd_next(repo: Path, run: str | None, answer: str | None, from_step: str | None) -> int:
    from cvtailor.state import Action, RunState, next_action
    try:
        deps = _deps(repo)
        state = RunState.load(_run_dir(repo, run))
    except (ConfigError, FactsError, FileNotFoundError) as exc:
        _print_action(Action(action="say", step="config", text=f"ERROR: {exc}"))
        return 1
    from cvtailor.state import LOCKED_TEXT, RunLocked, run_lock
    try:
        with run_lock(state.path):
            return _print_action(next_action(state, deps, answer=answer, from_step=from_step))
    except RunLocked:
        return _print_action(Action(action="say", step=state.step, text=LOCKED_TEXT))


def _ask_terminal(act) -> str | None:
    print(act.question, file=sys.stderr)
    for i, opt in enumerate(act.options, 1):
        print(f"  {i}) {opt}", file=sys.stderr)
    try:
        return input("answer> ").strip() or None
    except EOFError:
        return None


def _print_human(act) -> None:
    if act.action == "ask_user":
        print(act.question)
        print(f"Answer with `cvtailor run --answer <number>`: "
              + ", ".join(f"{i}) {o}" for i, o in enumerate(act.options, 1)))
    else:
        print(act.text or act.action)


def cmd_run(repo: Path, company: str | None, resume: str | None, run: str | None, answer: str | None,
            from_step: str | None, non_interactive: bool, as_json: bool, url: str | None = None,
            why: str | None = None) -> int:
    from datetime import date
    from cvtailor.autorun import run_until_stop
    from cvtailor.state import Action, init_run
    try:
        deps = _deps(repo)
        if company or url:
            paste = not as_json and not non_interactive and sys.stdin.isatty()
            state = init_run(repo, forced_resume=resume, resumes=deps.resumes, today=date.today(),
                             **_vacancy(company, url, paste))
            if why:
                state.letter_why = why.strip()
                state.save()
            run_dir = Path(state.run_dir)
        else:
            run_dir = _run_dir(repo, run)
    except (ConfigError, FactsError, FileNotFoundError) as exc:
        act = Action(action="say", step="config", text=f"ERROR: {exc}")
        _print_action(act) if as_json else print(act.text)
        return 1
    if answer is not None and not from_step and not (company or url):
        from cvtailor.state import RunState
        state = RunState.load(run_dir)
        if state.question is None:  # only a pending question takes an answer; anything else would just move on
            act = Action(action="say", step=state.step, text=(
                f"ERROR: the run is not waiting for an answer (step: {state.step}). After the run summary: "
                "`cvtailor final` checks the resume and the letter and exports them to PDF, `cvtailor revise` "
                "changes the resume, `cvtailor letter` changes the letter."))
            _print_action(act) if as_json else print(act.text)
            return 1
    interactive = not as_json and not non_interactive and sys.stdin.isatty()
    act = run_until_stop(run_dir, deps, answer=answer, from_step=from_step,
                         ask=_ask_terminal if interactive else None, auto_answer=non_interactive,
                         log=lambda m: print(f"[cvtailor] {m}", file=sys.stderr, flush=True))
    if as_json:
        return _print_action(act)
    _print_human(act)
    return 0


def cmd_letter(repo: Path, run: str | None, feedback: str | None, mode: str | None, max_chars: int | None,
               no_run: bool, as_json: bool, why: str | None = None) -> int:
    """Write the cover letter again for a run: with the candidate's requests, a shorter mode or a character limit."""
    from cvtailor.autorun import run_until_stop
    from cvtailor.state import LOCKED_TEXT, Action, RunLocked, RunState, run_lock
    try:
        deps = _deps(repo)
        run_dir = _run_dir(repo, run)
        state = RunState.load(run_dir)
    except (ConfigError, FactsError, FileNotFoundError) as exc:
        act = Action(action="say", step="letter", text=f"ERROR: {exc}")
        _print_action(act) if as_json else print(act.text)
        return 1
    if not state.applied and state.step not in ("letter", "report", "done"):
        act = Action(action="say", step=state.step, text="the resume part of this run is not finished yet: "
                     "run `cvtailor run` first; the letter is written right after the resume edits")
        _print_action(act) if as_json else print(act.text)
        return 1
    try:
        with run_lock(run_dir):
            state = RunState.load(run_dir)
            if feedback:
                state.letter_feedback.append(feedback.strip())
            if why:
                state.letter_why = why.strip()
            if max_chars:
                state.letter_max_chars = max_chars
            elif mode:
                state.letter_mode, state.letter_max_chars = mode, None
            state.letter_revise = True
            state.save()
    except RunLocked:
        act = Action(action="say", step=state.step, text=LOCKED_TEXT)
        _print_action(act) if as_json else print(act.text)
        return 1
    if no_run:
        print("Saved. Run `cvtailor next --from letter` (manual mode) or `cvtailor run --from letter`.")
        return 0
    act = run_until_stop(run_dir, deps, from_step="letter",
                         log=lambda m: print(f"[cvtailor] {m}", file=sys.stderr, flush=True))
    result = run_dir / "letter_result.json"
    if act.step == "report" and act.action == "say" and result.exists():
        # a rewrite only changes the letter: show its part of the summary, not the resume's again
        import json
        from cvtailor.report import LETTER_NEXT, letter_lines
        from cvtailor.state import tool_notes
        r = json.loads(result.read_text())
        notes = [f"Note: {n}" for n in tool_notes(RunState.load(run_dir).notes)]
        tail = [LETTER_NEXT]
        act = act.model_copy(update={"text": "\n".join(letter_lines(r) + notes + (tail if r.get("ok") else []))
                                     + "\n"})
    if as_json:
        return _print_action(act)
    _print_human(act)
    return 0


def cmd_revise(repo: Path, run: str | None, feedback: str, no_run: bool, as_json: bool) -> int:
    """Plan and apply a new round of suggestions on the same resume copy, from the candidate's requests."""
    from cvtailor.autorun import run_until_stop
    from cvtailor.state import LOCKED_TEXT, Action, RunLocked, RunState, run_lock
    try:
        deps = _deps(repo)
        run_dir = _run_dir(repo, run)
        state = RunState.load(run_dir)
    except (ConfigError, FactsError, FileNotFoundError) as exc:
        act = Action(action="say", step="revise", text=f"ERROR: {exc}")
        _print_action(act) if as_json else print(act.text)
        return 1
    if state.step not in ("done", "revise") or not state.copy_id:
        act = Action(action="say", step=state.step, text="revise: finish this run first with `cvtailor run`; "
                     "the resume is re-edited after the run summary")
        _print_action(act) if as_json else print(act.text)
        return 1
    try:
        with run_lock(run_dir):
            state = RunState.load(run_dir)
            state.revise_request = feedback.strip()
            state.save()
    except RunLocked:
        act = Action(action="say", step=state.step, text=LOCKED_TEXT)
        _print_action(act) if as_json else print(act.text)
        return 1
    if no_run:
        print("Saved. Run `cvtailor next --from revise` (manual mode) or `cvtailor run --from revise`.")
        return 0
    act = run_until_stop(run_dir, deps, from_step="revise",
                         log=lambda m: print(f"[cvtailor] {m}", file=sys.stderr, flush=True))
    if as_json:
        return _print_action(act)
    _print_human(act)
    return 0


def export_pdfs(client, state, deps) -> str:
    """Export the resume copy and the cover letter to PDF in the company folder; re-export replaces the files."""
    import json
    from cvtailor.letter import pdf_names
    from cvtailor.schemas import Vacancy
    vacancy = Vacancy.model_validate(json.loads((state.path / "vacancy.json").read_text()))
    names = pdf_names(deps.profile, vacancy, state.copy_name or "Resume", state.letter_name if state.letter_id else None)
    sources = {"resume": state.copy_id, "letter": state.letter_id}
    done = []
    for key, name in names.items():
        file_id = client.upload_pdf(name, state.folder_id, client.export_pdf(sources[key]), state.pdf_ids.get(key))
        state.pdf_ids[key] = file_id
        state.save()
        done.append(f"{name} (https://drive.google.com/file/d/{file_id}/view)")
    return "PDF in the company folder: " + "; ".join(done) + "."


def cmd_final(repo: Path, run: str | None, fix_layout: bool = False, export: bool = True,
              keep_layout: bool = False) -> int:
    import json
    from cvtailor.docmodel import has_suggestions
    from cvtailor.layout import check_layout
    from cvtailor.report import round_snapshots, rounds_acceptance
    from cvtailor.state import Action, RunState
    from cvtailor.verify import final_check
    try:
        deps = _deps(repo)
        state = RunState.load(_run_dir(repo, run))
    except (ConfigError, FactsError, FileNotFoundError) as exc:
        _print_action(Action(action="say", step="final", text=f"ERROR: {exc}"))
        return 1
    if not state.copy_id or not (state.applied or (state.edit_round and state.step == "done")):
        text = ("an edit round is in progress: run `cvtailor run` (or `cvtailor next`) to finish it first"
                if state.edit_round else "no copy with applied edits in this run yet")
        _print_action(Action(action="say", step="final", text=text))
        return 1
    try:
        rc = resume_by_id(deps.resumes, state.resume_id)
    except ConfigError as exc:
        _print_action(Action(action="say", step="final", text=f"ERROR: {exc}"))
        return 1
    try:
        client = deps.client_factory()
        final_doc = client.get_doc(state.copy_id)
    except AuthRequired:
        _print_action(Action(action="auth", step="final", text="run `cvtailor login`, then `cvtailor final`"))
        return 1
    run_dir = state.path
    snapshots = round_snapshots(run_dir)
    before = snapshots[0][0]  # read-only parts are checked against the copy before any edit round
    resume = parse_resume(before, rc.editable_companies)
    report = final_check(before, final_doc, resume, rc.editable_companies)
    outcomes = []
    try:
        outcomes = rounds_acceptance(snapshots, final_doc, rc.editable_companies)
    except ParseError:
        pass
    counts = {k: sum(o.outcome == k for o in outcomes) for k in ("accepted", "edited", "rejected")}
    layout, split_left = "", False
    if not has_suggestions(final_doc):
        try:
            res = check_layout(client, state.copy_id, fix_layout)
            layout = res.text(fix_layout)
            split_left = bool(res.split) and not res.problem  # a role longer than a page cannot be fixed
        except AuthRequired:
            _print_action(Action(action="auth", step="final", text="run `cvtailor login`, then `cvtailor final`"))
            return 1
        except Exception as exc:  # the layout check is advisory: never hide the final check behind it
            layout = f"Layout check skipped ({type(exc).__name__}: {str(exc)[:120]})."
    exported = ""
    if export and split_left and not keep_layout:
        exported = ("PDF not exported: a role is split across pages. Run `cvtailor final --fix-layout` to move it "
                    "and export, or `cvtailor final --keep-layout` to export as it is.")
    elif export and deps.cfg.cover_letter.export_pdf and report.ok and not has_suggestions(final_doc) and state.folder_id:
        try:
            exported = export_pdfs(client, state, deps)
        except AuthRequired:
            _print_action(Action(action="auth", step="final", text="run `cvtailor login`, then `cvtailor final`"))
            return 1
        except Exception as exc:
            exported = f"PDF export failed ({type(exc).__name__}: {str(exc)[:120]}); run `cvtailor final` again."
    elif export and has_suggestions(final_doc):
        exported = "PDF not exported yet: resolve every suggestion first."
    (run_dir / "final.json").write_text(json.dumps({"ok": report.ok, "problems": report.problems,
                                                    "outcomes": [o.model_dump() for o in outcomes], "counts": counts,
                                                    "layout": layout, "pdf": exported}, indent=2))
    text = ("Final check OK." if report.ok else "Final check found problems: " + "; ".join(report.problems[:5]))
    text += f" Edits: {counts['accepted']} accepted, {counts['edited']} edited, {counts['rejected']} rejected."
    if layout:
        text += " " + layout
    if exported:
        text += " " + exported
    _print_action(Action(action="say", step="final", text=text))
    return 0 if report.ok else 1


def cmd_eval_add(repo: Path, runs: list[str], set_dir: str, name: str | None) -> int:
    from cvtailor.evaluation import EvalError, add_case
    if name and len(runs) > 1:
        print("ERROR: --name works with one --from run")
        return 1
    try:
        resumes = load_resumes(repo)
    except ConfigError:
        resumes = []
    code = 0
    for r in runs:
        run = Path(r) if Path(r).is_dir() else repo / "runs" / r
        try:
            case = add_case(run, repo / set_dir if not Path(set_dir).is_absolute() else Path(set_dir), name, resumes)
        except (EvalError, FileNotFoundError) as exc:
            print(f"ERROR: {exc}")
            code = 1
            continue
        print(f"added {case.path}: check labels.yaml (class, expected_resume, expected_gaps), then set draft: false")
    return code


def cmd_eval_add_vacancy(repo: Path, vacancy: str, company: str, name: str, cls: str, resume: str | None,
                         set_dir: str, build: bool) -> int:
    from cvtailor.evaluation import EvalError, add_vacancy_case, build_reference, with_candidate
    set_path = Path(set_dir) if Path(set_dir).is_absolute() else repo / set_dir
    try:
        text = sys.stdin.read() if vacancy == "-" else Path(vacancy).read_text()
        case = add_vacancy_case(text, company, set_path, name, cls, resume)
    except (EvalError, FileNotFoundError) as exc:
        print(f"ERROR: {exc}")
        return 1
    print(f"added {case.path} (resume snapshot of {case.resume_id})")
    if not build:
        print("reference not built: run `cvtailor eval add --vacancy` again without --no-build, or delete the case")
        return 0
    try:
        base = with_candidate(set_path, _deps(repo))
        rows = build_reference(case, base, base.cfg.ai, repo / "eval" / "results" / "_reference" / case.name)
    except (ConfigError, FactsError, EvalError) as exc:
        print(f"ERROR: {exc}")
        return 1
    cost = sum(r.get("cost_usd") or 0 for r in rows.values())
    print(f"reference extract and analyze built ({cost:.3f} USD); check labels.yaml, then set draft: false")
    return 0


def cmd_eval_run(repo: Path, set_dir: str, steps: list[str], models: list[str], executor: str | None, repeat: int,
                 jobs: int, cases: list[str] | None, baseline: str | None, out: str | None) -> int:
    from cvtailor.evaluation import (EvalError, load_cases, load_rows, results_dir, run_matrix, summary_md, variants,
                                     with_candidate)
    try:
        set_path = Path(set_dir) if Path(set_dir).is_absolute() else repo / set_dir
        base = with_candidate(set_path, _deps(repo))
        chosen = load_cases(set_path, cases)
        plan = variants(steps, models, executor, base.cfg.ai)
        base_rows = load_rows(Path(baseline)) if baseline else None
    except (ConfigError, FactsError, FileNotFoundError, EvalError) as exc:
        print(f"ERROR: {exc}")
        return 1
    dest = Path(out) if out else results_dir(repo / "eval" / "results")
    total = len(plan) * len(chosen) * repeat
    print(f"[cvtailor] {total} step runs: {len(chosen)} cases x {len(plan)} variants x {repeat} repeats, "
          f"{jobs} at a time -> {dest}", file=sys.stderr, flush=True)
    rows = run_matrix(chosen, plan, repeat, base, dest, jobs,
                      log=lambda m: print(f"[cvtailor] {m}", file=sys.stderr, flush=True))
    text = summary_md(rows, base_rows)
    (dest / "summary.md").write_text(text)
    print(text)
    print(f"Results: {dest}")
    return 0 if all(r.get("done") for r in rows) else 1


def cmd_eval_report(results: str, baseline: str | None) -> int:
    from cvtailor.evaluation import EvalError, load_rows, summary_md
    try:
        rows = load_rows(Path(results))
        base_rows = load_rows(Path(baseline)) if baseline else None
    except EvalError as exc:
        print(f"ERROR: {exc}")
        return 1
    print(summary_md(rows, base_rows))
    return 0


def _judge_setup(repo: Path, results: str, judge: str, judge_model: str | None):
    from cvtailor.judge import judge_spec
    path = Path(results)
    if path.is_file():
        path = path.parent
    if not (path / "runs" / "tailor").is_dir():
        raise ConfigError(f"no tailor runs in {path}")
    return path, judge_spec(judge, judge_model), (repo / "prompts" / "judge_tailor.md").read_text()


def _log(message: str) -> None:
    print(f"[cvtailor] {message}", file=sys.stderr, flush=True)


def cmd_eval_judge(repo: Path, results: str, judge: str, judge_model: str | None, jobs: int, timeout_s: int) -> int:
    import json

    from cvtailor.evaluation import EvalError, load_rows, summary_md
    from cvtailor.judge import judge_results, usage_line
    try:
        path, spec, prompt = _judge_setup(repo, results, judge, judge_model)
        rows = load_rows(path)
    except (ConfigError, EvalError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 1
    found = judge_results(path, spec, prompt, timeout_s, jobs, log=_log)
    by_key = {(p.parent.parent.name, p.parent.name, int(p.name[1:])): m for p, m in found.items()}
    for r in rows:
        m = by_key.get((r.get("variant"), r.get("case"), r.get("repeat")))
        if r.get("step") == "tailor" and m:
            r.update(m)
    with (path / "results.jsonl").open("w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    text = summary_md(rows)
    (path / "summary.md").write_text(text)
    print(text)
    failed = [p for p, m in found.items() if m["judge"].startswith("none") and m["judge"] != "none: no edits"]
    print(f"Judged {len(found) - len(failed)} of {len(found)} tailor runs with {spec.name}. "
          + usage_line([m["judge_usage"] for m in found.values() if m["judge_usage"] is not None]))
    return 0 if not failed else 1


def cmd_eval_calibrate_judge(repo: Path, results: str, judge: str, judge_model: str | None, jobs: int,
                             timeout_s: int, all_spoils: bool = False) -> int:
    import json

    from cvtailor.judge import calibrate, calibration_md
    try:
        path, spec, prompt = _judge_setup(repo, results, judge, judge_model)
    except (ConfigError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 1
    rows, calls = calibrate(path, spec, prompt, timeout_s, jobs, log=_log, all_spoils=all_spoils)
    for name, items in (("judge-calibration.jsonl", rows), ("judge-calibration-calls.jsonl", calls)):
        with (path / name).open("w") as f:
            for r in items:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    text = f"Judge: {spec.name}.\n\n" + calibration_md(rows, calls)
    (path / "judge-calibration.md").write_text(text)
    print(text)
    return 0


class _Help(argparse.HelpFormatter):
    """Wraps a one-paragraph description; keeps text with line breaks (the examples) as written."""

    def _fill_text(self, text, width, indent):
        return text if "\n" in text else super()._fill_text(text, width, indent)


# Help of arguments that many commands share and define without one.
ARG_HELP = {"repo": "repository root (default: the current directory)",
            "run": "run folder under runs/ (default: the current run)",
            "answer": "answer to the pending question: an option number or text",
            "from_step": "rerun from this step"}

# Order of `cvtailor --help`: setup first, then the work, then manual mode and the eval tools.
COMMAND_ORDER = ("doctor", "setup", "login", "resumes", "facts", "profile", "run", "final", "letter", "revise",
                 "init", "next", "eval")
# (description, examples) of the commands whose parsers do not set them inline.
HELP_DOCS = {
    "login": ("Sign in to Google in the browser and save token.json (Docs and Drive access). Needs "
              "credentials.json. An app in Testing mode signs you out after 7 days: run it again then.",
              ["cvtailor login"]),
    "resumes": ("Base resumes in resumes.yaml: add one from its Google Docs link, check the layout of all.", []),
    "facts": ("The fact base (facts.json): draft it with the model, review it, verify, reject or edit facts, check "
              "it against the resumes.", []),
    "facts check": ("Validate facts.json: the schema, role and skill references, numbers in claims against the "
                    "metrics, unresolved conflict notes. Unless --offline, also that every used_in quote is in the "
                    "live resume and every number in a covered resume block is backed by a fact. Exit code 1 on "
                    "any problem.", ["cvtailor facts check", "cvtailor facts check --offline"]),
    "facts stats": (None, ["cvtailor facts stats"]),
    "profile": ("Your profile for cover letters (profile.yaml): create it, check it, change the motivation list. "
                "You write the contacts yourself.", []),
    "profile init": (None, ["cvtailor profile init"]),
    "profile check": (None, ["cvtailor profile check"]),
    "profile motivation": ("The motivation list: what you look for in work, one concrete item each.", []),
    "profile motivation remove": (None, ["cvtailor profile motivation remove product-vision"]),
    "run": ("Tailor a resume to a vacancy: run the pipeline, calling the model set in config.yaml (ai.executor) "
            "for every AI step, until it needs you. Start a run with --company (vacancy text on stdin) or --url; "
            "without them it continues the current run. It stops on a question (answer with --answer), a "
            "message, a Google sign-in, or the end with the run summary. Calls Google and the model; one call can "
            "take several minutes. Writes the run folder under runs/.",
            ["pbpaste | cvtailor run --company Acme", "cvtailor run --url https://jobs.example.com/123 --why 'I use "
             "their product every day'", "cvtailor run --answer 2", "cvtailor run --json"]),
    "final": ("After you accepted or rejected every suggestion in the resume copy and the letter in Google Docs: "
              "check the copy (no suggestions left, numbers backed by facts, no role split across pages) and, when "
              "it is clean, export the resume and the letter to PDF in the company folder. Exit code 0: clean; 1: "
              "something to fix, printed.", ["cvtailor final", "cvtailor final --fix-layout"]),
    "init": ("Manual mode, for when no scripted model call works: start a run without calling the model. The "
             "vacancy text comes on stdin, or from the page with --url. Prints the run folder; `next` drives it.",
             ["pbpaste | cvtailor init --company Acme", "cvtailor init --url https://jobs.example.com/123"]),
    "next": ("Manual mode: advance the current run by its deterministic steps until it needs something, and print "
             "that as one JSON action: ai (write the step's output file from its prompt and input files), "
             "ask_user, say, auth or done. --answer answers a pending question; --from reruns from a step "
             "(extract, route, copy, analyze, tailor, review, apply, comment, letter, report, or revise). Calls "
             "Google. Exit code 1 when the run cannot be loaded.",
             ["cvtailor next", "cvtailor next --answer 1", "cvtailor next --from tailor"]),
    "eval": ("Eval set: freeze runs into cases, run steps with other models, compare results, judge the tailor "
             "plans with a second model.", []),
    "eval report": ("Print the summary of an `eval run` results folder; with --baseline, the difference to an "
                    "earlier one. Reads files only.",
                    ["cvtailor eval report eval/results/2026-12-01",
                     "cvtailor eval report eval/results/2026-12-01 --baseline eval/results/2026-11-30"]),
    "eval judge": ("Grade every tailor plan of an eval results folder with a second model (Codex by default): a "
                   "0-3 score and an issue per edit, a 1-5 score per plan. Writes judge.json per run, adds judge_* "
                   "columns to results.jsonl and summary.md, prints the token use. One judge call per plan.",
                   ["cvtailor eval judge eval/results/2026-12-01",
                    "cvtailor eval judge eval/results/2026-12-01 --judge claude --jobs 2"]),
    "eval calibrate-judge": ("Check the judge on spoiled copies of the plans: one edit per plan is made vague, "
                             "loses its specifics, stuffs keywords, goes off target or changes nothing, and the "
                             "judge should score it 1 or less without scoring original edits 0. Writes "
                             "judge-calibration.jsonl, judge-calibration-calls.jsonl and judge-calibration.md. Two "
                             "judge calls per plan; --all-spoils spoils every way that fits.",
                             ["cvtailor eval calibrate-judge eval/results/2026-12-01",
                              "cvtailor eval calibrate-judge eval/results/2026-12-01 --all-spoils"]),
}


def walk_parsers(parser: argparse.ArgumentParser, path: tuple[str, ...] = ()):
    """(command path, parser) for every command and subcommand, depth first."""
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, sp in action.choices.items():
                yield path + (name,), sp
                yield from walk_parsers(sp, path + (name,))


def _apply_help_docs(parser: argparse.ArgumentParser) -> None:
    for path, sp in walk_parsers(parser):
        sp.formatter_class = _Help
        for action in sp._actions:
            if action.help is None and action.dest in ARG_HELP:
                action.help = ARG_HELP[action.dest]
        description, examples = HELP_DOCS.get(" ".join(path), (None, None))
        if description:
            sp.description = description
        if examples:
            sp.epilog = "examples:\n" + "\n".join(f"  {e}" for e in examples)


def build_parser() -> argparse.ArgumentParser:
    """The whole command line; `parser.groups` maps each top-level command to its parser."""
    parser = argparse.ArgumentParser(
        prog="cvtailor", formatter_class=_Help,
        description="Tailor a Google Docs resume to a job posting with verified facts only, and write a cover "
                    "letter for it.",
        epilog="setup:   doctor, setup, login, resumes, facts, profile\n"
               "work:    run, final, letter, revise\n"
               "manual:  init, next (you write the AI steps yourself)\n"
               "quality: eval\n\n"
               "Start with `cvtailor setup`. `cvtailor <command> --help` describes each command; docs/cli.md has "
               "them all.")
    parser.add_argument("--version", action="version", version=f"cvtailor {version('cvtailor')}")
    sub = parser.add_subparsers(dest="group", metavar="<command>")
    doc = sub.add_parser(
        "doctor", help="check the setup: model command, Google sign-in and access, resumes, facts, profile",
        description="Check every setup step and print ok / warn / fail with one line of what to do. "
                    "Exit code 0: no fail; 1: at least one fail. Reads the local files and, unless --offline, "
                    "Google (opens the output folder and every resume). Never opens a browser.",
        epilog="examples:\n  cvtailor doctor\n  cvtailor doctor --offline\n  cvtailor doctor --json",
        formatter_class=_Help)
    doc.add_argument("--offline", action="store_true", help="skip the checks that call Google")
    doc.add_argument("--json", dest="as_json", action="store_true",
                     help="print a JSON list of {step, status, message, fix}")
    doc.add_argument("--repo", default=".")
    stp = sub.add_parser(
        "setup", help="the next setup step to do, one at a time (uses the doctor checks)",
        description="Run the doctor checks and print the one next thing to do. Actions: run (a command to run "
                    "now), ask_user (ask the question, then run the command with the answer in place of {answer}), "
                    "user_action (something the user does, e.g. in a browser, with a command when one helps), "
                    "done (setup complete; lists warnings). After a run or user_action, call setup again. "
                    "Calls Google. Exit code 0.",
        epilog="examples:\n  cvtailor setup\n  cvtailor setup --json\n  cvtailor setup --step token",
        formatter_class=_Help)
    stp.add_argument("--step", help="show this step even when it passes: python, config, model, credentials, "
                                    "token, folder, resumes, facts, profile, gitignore")
    stp.add_argument("--json", dest="as_json", action="store_true",
                     help='print {"action", "step", "text", "question"?, "command"?, "then"?, "docs"?, '
                          '"warnings"?}')
    stp.add_argument("--repo", default=".")
    stp_sub = stp.add_subparsers(dest="setup_command")
    stp_folder = stp_sub.add_parser(
        "folder", help="set the Drive folder for tailored copies from its link",
        description="Take the folder id from a Drive folder link, check that it is a folder you can add files to "
                    "(when signed in to Google), and write it as output_folder_id in config.yaml. Creates config.yaml "
                    "from config.example.yaml if it is missing; otherwise keeps its comments and saves the old file "
                    "as config.yaml.bak-<time>. Exit code 0: written; 1: bad link or the folder fails the check.",
        epilog="examples:\n  cvtailor setup folder https://drive.google.com/drive/folders/1AbC...\n"
               "  cvtailor setup folder 1AbC...",
        formatter_class=_Help)
    stp_folder.add_argument("link", help="the folder's Drive link, or its id")
    stp_folder.add_argument("--repo", default=".")
    stp_git = stp_sub.add_parser(
        "gitignore", help="check that private files stay out of git",
        description="Check that credentials, the token, configs, the profile, the facts, runs and the backups of "
                    "them are in .gitignore and not tracked by git. With --fix, append the missing lines to "
                    ".gitignore. Tracked files are only reported, with the git command that untracks them. Exit "
                    "code 0: all private files are ignored and untracked.",
        epilog="examples:\n  cvtailor setup gitignore\n  cvtailor setup gitignore --fix",
        formatter_class=_Help)
    stp_git.add_argument("--fix", action="store_true", help="append the missing lines to .gitignore")
    stp_git.add_argument("--repo", default=".")
    res = sub.add_parser("resumes", help="base resumes: add one from its link, check the layout")
    res_sub = res.add_subparsers(dest="command")
    res_add = res_sub.add_parser(
        "add", help="add a base resume to resumes.yaml from its Google Docs link",
        description="Read the document (you must be signed in), check its layout, and add it to resumes.yaml. "
                    "The label defaults to the Subtitle (the headline under your name) up to '|', the id to the label "
                    "as a slug, the target role to the whole Subtitle. Keeps the file's comments, replaces a file "
                    "that holds only the example's entries, backs up the old file. Exit code 0: added; 1: not added "
                    "(bad link, no access, a layout problem, a taken id).",
        epilog="examples:\n  cvtailor resumes add https://docs.google.com/document/d/1AbC.../edit\n"
               "  cvtailor resumes add 1AbC... --label 'QA Lead' --focus 'QA lead for a product team'",
        formatter_class=_Help)
    res_add.add_argument("link", help="the document's Google Docs link, or its id")
    res_add.add_argument("--label", help="short name, shown in questions and the run summary (default: from the Subtitle)")
    res_add.add_argument("--id", dest="resume_id", help="id in resumes.yaml (default: the label as a slug)")
    res_add.add_argument("--focus", help="the role this resume targets, for picking a resume per vacancy "
                                         "(default: the Subtitle)")
    res_add.add_argument("--repo", default=".")
    res_chk = res_sub.add_parser(
        "check", help="check the layout of the resumes in resumes.yaml",
        description="Read every resume in resumes.yaml (or one) and print what keeps it from being edited, in "
                    "Google Docs terms. Calls Google. Exit code 1 when a resume cannot be used.",
        epilog="examples:\n  cvtailor resumes check\n  cvtailor resumes check --id senior-sdet",
        formatter_class=_Help)
    res_chk.add_argument("--id", dest="resume_id", help="check only this resume")
    res_chk.add_argument("--repo", default=".")
    prof = sub.add_parser("profile", help="your profile for cover letters: create, check, name, motivation")
    prof_sub = prof.add_subparsers(dest="command")
    p_init = prof_sub.add_parser(
        "init", help="create profile.yaml with empty contacts",
        description="Create profile.yaml from profile.example.yaml with its comments, but without the example's "
                    "contacts, motivation and relocation. Does nothing when the file exists. Write the contacts "
                    "yourself: they stay local and never go to a model.")
    p_check = prof_sub.add_parser(
        "check", help="show what profile.yaml holds",
        description="Validate profile.yaml and print which contacts are filled (not their values), the motivation "
                    "items and the relocation base. Exit code 1 when the file is missing or invalid.")
    p_name = prof_sub.add_parser(
        "name", help="set the name that signs your letters",
        description="Set contacts.name in profile.yaml: it signs the cover letter and goes into the PDF file names "
                    "(CV - <role> - <name>). Changes only that line; backs up the old file. The name stays local "
                    "and never goes to a model.",
        epilog="examples:\n  cvtailor profile name 'Jane Doe'", formatter_class=_Help)
    p_name.add_argument("name", help="your full name, as it should appear under the letter")
    p_mot = prof_sub.add_parser("motivation", help="add or remove what you look for in work")
    p_mot_sub = p_mot.add_subparsers(dest="mcommand", required=True)
    p_add = p_mot_sub.add_parser(
        "add", help="add one motivation item",
        description="Add one concrete thing you look for in work. The letter connects these items to what a "
                    "company says about itself and never invents motivation beyond them. Rewrites only the "
                    "motivation list (comments inside it are not kept); backs up the old file.",
        epilog="examples:\n  cvtailor profile motivation add --text 'Build test infrastructure other engineers rely "
               "on.'\n  cvtailor profile motivation add --id product-vision --text 'A company that knows what it "
               "builds and why.'", formatter_class=_Help)
    p_add.add_argument("--text", required=True, help="one concrete item, one sentence")
    p_add.add_argument("--id", help="lowercase id with hyphens (default: from the first words of the text)")
    p_rm = p_mot_sub.add_parser("remove", help="remove one motivation item",
                                description="Remove a motivation item by id; backs up the old file.")
    p_rm.add_argument("id", help="the motivation item's id (profile check lists them)")
    for sp in (p_init, p_check, p_name, p_add, p_rm):
        sp.add_argument("--repo", default=".")
    facts = sub.add_parser("facts", help="the fact base: build, review, verify, check")
    facts_sub = facts.add_subparsers(dest="command")
    check = facts_sub.add_parser("check", help="validate facts.json and its quotes against the resumes")
    check.add_argument("--offline", action="store_true", help="skip reading resumes from Google")
    check.add_argument("--repo", default=".", help="repository root (default: current directory)")
    f_stats = facts_sub.add_parser("stats", help="how many facts are verified, per role",
                                   description="Count verified facts per role. Reads facts.json only.")
    f_rev = facts_sub.add_parser(
        "review", help="list facts compactly, per role, for checking",
        description="Print facts grouped by role: id, [ok] verified or [--] not, type, claim, then the resumes that "
                    "already say it, metrics and notes. Reads facts.json only.",
        epilog="examples:\n  cvtailor facts review --unverified\n  cvtailor facts review --role acme-senior-sdet",
        formatter_class=_Help)
    f_rev.add_argument("--role", help="only this role id")
    f_rev.add_argument("--unverified", action="store_true", help="only facts not verified yet")
    f_ver = facts_sub.add_parser(
        "verify", help="mark facts as verified (true and correct)",
        description="Mark facts verified; only verified facts are used for edits. Writes facts.json; the first change "
                    "of a day saves the old file as facts.json.bak-<date>.",
        epilog="examples:\n  cvtailor facts verify f-001 f-002 f-007\n  cvtailor facts verify f-003 --undo",
        formatter_class=_Help)
    f_ver.add_argument("ids", nargs="+", metavar="ID", help="fact ids, e.g. f-001")
    f_ver.add_argument("--undo", action="store_true", help="mark them not verified instead")
    f_rej = facts_sub.add_parser(
        "reject", help="delete wrong facts",
        description="Delete facts and their evidence links; a skill whose only evidence goes is removed too. Writes "
                    "facts.json (backup as for verify).",
        epilog="examples:\n  cvtailor facts reject f-012 f-013", formatter_class=_Help)
    f_rej.add_argument("ids", nargs="+", metavar="ID", help="fact ids, e.g. f-012")
    f_edit = facts_sub.add_parser(
        "edit", help="change the wording of a fact",
        description="Replace a fact's claim. A number the fact's metrics do not hold is kept, with a warning: edits "
                    "cannot use it until `facts metric` adds it. Writes facts.json (backup as for verify).",
        epilog="examples:\n  cvtailor facts edit f-004 --claim 'Mentored four QA engineers.' --verify",
        formatter_class=_Help)
    f_edit.add_argument("id", metavar="ID", help="the fact id, e.g. f-004")
    f_edit.add_argument("--claim", required=True, help="the new wording")
    f_edit.add_argument("--verify", action="store_true", help="also mark it verified")
    f_build = facts_sub.add_parser(
        "build", help="draft facts.json with a model from your resumes (and a master CV file)",
        description="Read every resume in resumes.yaml (you must be signed in) and, with --extra, a master CV or a "
                    "LinkedIn export (.txt, .md or .pdf), and ask the model of the tailor step to draft facts.json "
                    "by prompts/build_facts.md. Every fact is unverified. Links the program can disprove (quotes not "
                    "in the resume, unknown skills) are removed; claims are never changed. Writes facts_report.md "
                    "next to it. Refuses to replace a file with verified facts without --force; a replaced file is "
                    "backed up. Takes several minutes and calls the model once (twice on a failure).",
        epilog="examples:\n  cvtailor facts build\n  cvtailor facts build --extra ~/master-cv.pdf\n"
               "  cvtailor facts build --out /tmp/facts-draft.json",
        formatter_class=_Help)
    f_build.add_argument("--extra", help="a master CV or LinkedIn export: .txt, .md or .pdf")
    f_build.add_argument("--out", help="write here instead of facts_path from config.yaml")
    f_build.add_argument("--force", action="store_true", help="replace a facts file that has verified facts")
    f_build.add_argument("--timeout", type=int, default=900, help="seconds for the model call (default 900)")
    f_link = facts_sub.add_parser(
        "link", help="tie a fact to the resume paragraph that states it",
        description="Add a used_in link: the fact backs this paragraph of the resume (its numbers, and what edits "
                    "may keep). The quote may be approximate: the command reads the resume (you must be signed in), "
                    "finds the paragraph it matches clearly and stores that paragraph's exact text; when no paragraph "
                    "matches clearly, it shows the closest two and changes nothing. With --remove it drops the fact's "
                    "links to that resume (only the one with --quote, when given) without reading the resume. Writes "
                    "facts.json (backup as for verify).",
        epilog="examples:\n  cvtailor facts link f-001 --resume senior-sdet --quote 'shared test platform used by 40 "
               "engineers'\n  cvtailor facts link f-020 --resume senior-sdet --remove", formatter_class=_Help)
    f_link.add_argument("id", metavar="ID", help="the fact id, e.g. f-001")
    f_link.add_argument("--resume", required=True, help="the resume id from resumes.yaml")
    f_link.add_argument("--quote", help="the paragraph text, or a part of it; approximate is fine")
    f_link.add_argument("--remove", action="store_true", help="remove the link instead of adding one")
    f_metric = facts_sub.add_parser(
        "metric", help="add or remove a number a fact states",
        description="Add a metric to a fact, so edits may use its number. Its numbers must already be in the fact's "
                    "claim or one of its quotes: change the claim first otherwise. --remove drops a metric by its "
                    "value. Writes facts.json (backup as for verify).",
        epilog="examples:\n  cvtailor facts metric f-001 --value '40 engineers' --meaning 'engineers who use the "
               "platform'\n  cvtailor facts metric f-001 --remove '40 engineers'", formatter_class=_Help)
    f_metric.add_argument("id", metavar="ID", help="the fact id, e.g. f-001")
    f_metric.add_argument("--value", help="the number with its unit, as the fact states it")
    f_metric.add_argument("--meaning", help="what the number counts")
    f_metric.add_argument("--remove", metavar="VALUE", help="remove the metric with this value instead")
    f_skill = facts_sub.add_parser(
        "skill", help="mark a skill basic, give it evidence, or remove it",
        description="Change one skill of the skills list. A skill with neither evidence nor `basic` stays in your "
                    "resumes as written, but no edit adds it to one: --basic says you stand behind it without a "
                    "fact to show (test design, everyday tools), --evidence ties it to facts that show it. --remove "
                    "drops a skill that is wrong, with its mentions in facts. Writes facts.json (backup as for "
                    "verify).",
        epilog="examples:\n  cvtailor facts skill 'Test strategy' --basic\n  cvtailor facts skill k6 --evidence f-009"
               "\n  cvtailor facts skill BrowserStack --remove", formatter_class=_Help)
    f_skill.add_argument("name", help="the skill's name or one of its aliases")
    f_skill.add_argument("--basic", action="store_true", help="mark it basic: no evidence needed")
    f_skill.add_argument("--not-basic", action="store_true", help="drop the basic mark")
    f_skill.add_argument("--evidence", nargs="+", metavar="ID", help="fact ids that show the skill")
    f_skill.add_argument("--remove", action="store_true", help="remove the skill")
    for sp in (f_stats, f_rev, f_ver, f_rej, f_edit, f_link, f_metric, f_skill, f_build):
        sp.add_argument("--repo", default=".")

    init = sub.add_parser("init", help="start a run; vacancy text on stdin or --url")
    init.add_argument("--company", help="required unless the --url page names the company")
    init.add_argument("--url", help="vacancy link: the page is downloaded unless the text is on stdin")
    init.add_argument("--resume", help="skip routing and use this resume id")
    init.add_argument("--repo", default=".")
    nxt = sub.add_parser("next", help="advance the current run and print the next action as JSON")
    nxt.add_argument("--run")
    nxt.add_argument("--answer")
    nxt.add_argument("--from", dest="from_step")
    nxt.add_argument("--repo", default=".")
    rn = sub.add_parser("run", help="run the pipeline, calling the model for every AI step, until it needs you")
    rn.add_argument("--company", help="start a new run for this company; vacancy text on stdin")
    rn.add_argument("--url", help="start a new run from a vacancy link (company from the page unless --company)")
    rn.add_argument("--resume", help="with --company: skip routing and use this resume id")
    rn.add_argument("--run", help="continue this run folder (default: the current run)")
    rn.add_argument("--answer", help="answer to the pending question")
    rn.add_argument("--from", dest="from_step")
    rn.add_argument("--non-interactive", action="store_true", help="never ask: take the top-ranked option")
    rn.add_argument("--why", help="with --company/--url: why this company, in the candidate's words (for the letter)")
    rn.add_argument("--json", dest="as_json", action="store_true", help="print the stopping action as one JSON line")
    rn.add_argument("--repo", default=".")
    fin = sub.add_parser("final", help="check the copy after you resolved all suggestions in Google Docs")
    fin.add_argument("--run")
    fin.add_argument("--fix-layout", action="store_true",
                     help="move a role split across two pages to the next page (edits the copy directly)")
    fin.add_argument("--repo", default=".")
    fin.add_argument("--keep-layout", action="store_true",
                     help="export the PDFs even though a role is split across pages")
    fin.add_argument("--no-export", action="store_true",
                     help="do not export the resume and the cover letter to PDF after a clean check")
    let = sub.add_parser(
        "letter", help="write the cover letter of a run again: with requested changes, shorter, or within a limit",
        formatter_class=_Help,
        description=(
            "Rewrite the cover letter of a run (default: the current run) and update its Google Doc.\n"
            "The letter is first written by `cvtailor run` right after the resume edits; use this command\n"
            "for changes. Requests accumulate across calls. Calls the model like `cvtailor run`.\n\n"
            "Reads: the run folder, facts.json, profile.yaml (motivation, relocation, contacts for the header).\n"
            "Writes: runs/<run>/letter.json, letter.txt, letter_result.json, summary.txt; the letter Google Doc\n"
            "(a new document if the old one was edited by hand). Network: Google Drive and Docs, the model."),
        epilog=(
            "lengths (characters with spaces, without the contacts header):\n"
            "  full   1300-1800, at most 2000 (default)\n"
            "  short  650-900, at most 1000\n"
            "  --max-chars N   at most N, for a site with a field limit\n\n"
            "examples:\n"
            "  cvtailor letter --feedback \"mention the metrics dashboards, drop the relocation sentence\"\n"
            "  cvtailor letter --why \"I use their database every day and want to work on it from the inside\"\n"
            "  cvtailor letter --short\n"
            "  cvtailor letter --max-chars 900 --json\n\n"
            "output: the run summary as text, or with --json one action line as for `cvtailor run`.\n"
            "exit code: 0 when the command ran (check the action), 1 on a configuration error."))
    let.add_argument("--feedback", help="what to change, in the candidate's words")
    let.add_argument("--why", help="why this company, in the candidate's words: the letter's motivation for this run")
    size = let.add_mutually_exclusive_group()
    size.add_argument("--short", dest="mode", action="store_const", const="short", help="short letter (650-900)")
    size.add_argument("--full", dest="mode", action="store_const", const="full", help="full letter (1300-1800)")
    size.add_argument("--max-chars", type=int, metavar="N", help="hard character limit, e.g. a form field")
    let.add_argument("--run", help="run folder (default: the current run)")
    let.add_argument("--no-run", action="store_true",
                     help="only save the request; then `cvtailor next --from letter` for manual mode")
    let.add_argument("--json", dest="as_json", action="store_true", help="print the stopping action as one JSON line")
    let.add_argument("--repo", default=".")
    rev = sub.add_parser(
        "revise", help="re-edit the tailored resume copy of a run from the candidate's requests",
        formatter_class=_Help,
        description=(
            "Plan and apply a new round of suggestions on the same resume copy (default: the current run).\n"
            "Accept or reject every suggestion in Google Docs first: the round starts from the copy's current\n"
            "text, hand edits included. Runs analyze, tailor, the validators, the second-model review, apply,\n"
            "verify and the comments again. The cover letter is kept: change it with `cvtailor letter`.\n"
            "Requests accumulate across rounds. Calls the model like `cvtailor run`.\n\n"
            "Reads: the run folder, facts.json, the resume copy. Writes: runs/<run>/rounds/<n>/ (the previous\n"
            "round), new copy.json, analysis.json, plan.json, review.json, verify.json, summary.txt; suggestions\n"
            "and comments in the copy. Network: Google Drive and Docs, the model, the reviewer."),
        epilog=(
            "examples:\n"
            "  cvtailor revise --feedback \"drop the Kubernetes bullet, stress load testing more\"\n"
            "  cvtailor revise --feedback \"shorten the summary\" --json\n\n"
            "output: the run summary as text, or with --json one action line as for `cvtailor run`.\n"
            "exit code: 0 when the command ran (check the action), 1 on a configuration error."))
    rev.add_argument("--feedback", required=True, help="what to change in the resume, in the candidate's words")
    rev.add_argument("--run", help="run folder (default: the current run)")
    rev.add_argument("--no-run", action="store_true",
                     help="only save the request; then `cvtailor next --from revise` for manual mode")
    rev.add_argument("--json", dest="as_json", action="store_true", help="print the stopping action as one JSON line")
    rev.add_argument("--repo", default=".")
    ev = sub.add_parser("eval", help="eval set: freeze runs into cases, run steps with other models, compare")
    ev_sub = ev.add_subparsers(dest="command")
    ev_add = ev_sub.add_parser(
        "add", help="freeze finished runs into eval cases",
        formatter_class=_Help,
        description=(
            "Copy a finished run into an eval case: the vacancy, the resume copy as the run read it, the resume\n"
            "summaries for routing, and the run's extract and analyze outputs (reference inputs for later steps).\n"
            "labels.yaml is drafted from the run: check class, expected_resume and expected_gaps, then set\n"
            "draft: false. Reads: runs/<run>/. Writes: <set>/<case>/. Network: none."),
        epilog=("examples:\n  cvtailor eval add --from 2026-11-27_acme\n  cvtailor eval add --from runs/a runs/b\n"
                "  cvtailor eval add --vacancy pm.txt --company Acme --name far-acme-pm --class far"))
    src = ev_add.add_mutually_exclusive_group(required=True)
    src.add_argument("--from", dest="runs", nargs="+", help="run folders or names in runs/")
    src.add_argument("--vacancy", help="a vacancy text file (- for stdin) to add without a run; needs --company "
                                       "and --name; builds the reference extract and analyze with the model")
    ev_add.add_argument("--company", help="with --vacancy: company name")
    ev_add.add_argument("--class", dest="cls", default="TODO", choices=["core", "adjacent", "far", "TODO"],
                        help="with --vacancy: core | adjacent | far")
    ev_add.add_argument("--resume", help="with --vacancy: base resume id whose snapshot the case uses "
                                         "(default: the most frequent in the set)")
    ev_add.add_argument("--no-build", action="store_true", help="with --vacancy: do not call the model yet")
    ev_add.add_argument("--set", default="eval/private", help="eval set folder (default: eval/private, git-ignored)")
    ev_add.add_argument("--name", help="case name (default: the run folder name)")
    ev_add.add_argument("--repo", default=".")
    ev_run = ev_sub.add_parser(
        "run", help="run steps of the eval cases with chosen models and summarize",
        formatter_class=_Help,
        description=(
            "Run each chosen step on every case, once per model and repeat, on the frozen inputs: a step never\n"
            "sees another step's new output. Uses the scripted model calls and the second reviewer of\n"
            "config.yaml; nothing touches Google and no edits are applied.\n\n"
            "Metrics: extract (must-haves, hooks), route (choice vs expected_resume), analyze (gaps vs\n"
            "expected_gaps), tailor (ops, dropped by validators, reviewer partial/unsupported, fix rounds),\n"
            "letter (passed, length, reviewer flags); retries, model time, tokens and cost for all.\n\n"
            "Writes: eval/results/<stamp>/results.jsonl, summary.md and one run folder per step run.\n"
            "Network: the model and the reviewer."),
        epilog=(
            "examples:\n"
            "  cvtailor eval run --steps tailor letter                   # the configured models\n"
            "  cvtailor eval run --steps tailor --models sonnet opus --repeat 2\n"
            "  cvtailor eval run --steps extract route --executor codex\n"
            "  cvtailor eval run --steps tailor --baseline eval/results/2026-11-30_101500\n\n"
            "exit code: 0 when every step run finished, 1 otherwise or on a configuration error."))
    ev_run.add_argument("--set", default="eval/private", help="eval set folder (default: eval/private)")
    ev_run.add_argument("--steps", nargs="+", required=True, help="steps to evaluate: extract route analyze tailor letter")
    ev_run.add_argument("--models", nargs="+", default=[], help="models to compare; `default` = the configured one")
    ev_run.add_argument("--executor", choices=["claude", "codex", "antigravity"],
                        help="run the steps with this tool instead of the configured one")
    ev_run.add_argument("--repeat", type=int, default=1, help="runs per case and model (models vary; default 1)")
    ev_run.add_argument("--jobs", type=int, default=2, help="step runs at a time (default 2)")
    ev_run.add_argument("--cases", nargs="+", help="only these case names")
    ev_run.add_argument("--baseline", help="earlier results folder: show each metric's change")
    ev_run.add_argument("--out", help="results folder (default: eval/results/<stamp>)")
    ev_run.add_argument("--repo", default=".")
    ev_rep = ev_sub.add_parser("report", help="print the summary of a results folder, optionally against a baseline")
    ev_rep.add_argument("results", help="results folder or results.jsonl")
    ev_rep.add_argument("--baseline", help="earlier results folder")
    for name, help_text in (("judge", "grade every tailor plan of a results folder for the vacancy with a second "
                                      "model; adds judge_* metrics to results.jsonl and summary.md"),
                            ("calibrate-judge", "check the judge on spoiled copies of the plans of a results "
                                                "folder; writes judge-calibration.md")):
        ev_j = ev_sub.add_parser(name, help=help_text)
        ev_j.add_argument("results", help="results folder of an `eval run` with the tailor step")
        ev_j.add_argument("--judge", default="codex", choices=["codex", "claude", "antigravity"],
                          help="tool that judges (default codex: another family than the default writer)")
        ev_j.add_argument("--judge-model", help="model for the judge tool (default: the tool's own)")
        ev_j.add_argument("--jobs", type=int, default=4, help="judge calls at a time (default 4)")
        ev_j.add_argument("--timeout", type=int, default=120, help="seconds per judge call (default 120)")
        ev_j.add_argument("--repo", default=".")
        if name == "calibrate-judge":
            ev_j.add_argument("--all-spoils", action="store_true",
                              help="spoil every plan in every way that fits (about 2.5x the calls) instead of "
                                   "one way per plan, rotated")
    lgn = sub.add_parser("login", help="sign in to Google (opens a browser)")
    lgn.add_argument("--repo", default=".")

    parser.groups = sub.choices
    # shortcut: _choices_actions is argparse's private list behind the help listing; stable since 3.2
    sub._choices_actions.sort(key=lambda a: COMMAND_ORDER.index(a.dest) if a.dest in COMMAND_ORDER else 99)
    _apply_help_docs(parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if args.group == "setup" and args.setup_command == "gitignore":
        return cmd_setup_gitignore(Path(args.repo), args.fix)
    if args.group == "setup" and args.setup_command == "folder":
        return cmd_setup_folder(Path(args.repo), args.link)
    if args.group == "setup":
        return cmd_setup(Path(args.repo), args.step, args.as_json)
    if args.group == "profile":
        if not args.command:
            parser.groups["profile"].print_help()
            return 2
        return cmd_profile(Path(args.repo), args)
    if args.group == "resumes":
        if args.command == "add":
            return cmd_resumes_add(Path(args.repo), args.link, args.label, args.resume_id, args.focus)
        if args.command == "check":
            return cmd_resumes_check(Path(args.repo), args.resume_id)
        parser.groups["resumes"].print_help()
        return 2
    if args.group == "doctor":
        return cmd_doctor(Path(args.repo), args.offline, args.as_json)
    if args.group == "facts" and getattr(args, "command", None) == "check":
        return cmd_facts_check(Path(args.repo), args.offline)
    if args.group == "facts" and getattr(args, "command", None) == "build":
        return cmd_facts_build(Path(args.repo), args.extra, args.out, args.force, args.timeout)
    if args.group == "facts" and getattr(args, "command", None):
        return cmd_facts_edit(Path(args.repo), args)
    if args.group == "init":
        if not args.company and not args.url:
            parser.error("init needs --company or --url")
        return cmd_init(Path(args.repo), args.company, args.resume, args.url)
    if args.group == "next":
        return cmd_next(Path(args.repo), args.run, args.answer, args.from_step)
    if args.group == "run":
        return cmd_run(Path(args.repo), args.company, args.resume, args.run, args.answer, args.from_step,
                       args.non_interactive, args.as_json, args.url, args.why)
    if args.group == "final":
        return cmd_final(Path(args.repo), args.run, args.fix_layout, not args.no_export, args.keep_layout)
    if args.group == "letter":
        if args.max_chars is not None and args.max_chars < 300:
            parser.error("--max-chars must be at least 300")
        return cmd_letter(Path(args.repo), args.run, args.feedback, args.mode, args.max_chars, args.no_run,
                          args.as_json, args.why)
    if args.group == "revise":
        if not args.feedback.strip():
            parser.error("--feedback must say what to change")
        return cmd_revise(Path(args.repo), args.run, args.feedback, args.no_run, args.as_json)
    if args.group == "eval":
        if args.command == "add":
            if args.vacancy:
                if not args.company or not args.name:
                    parser.error("--vacancy needs --company and --name")
                return cmd_eval_add_vacancy(Path(args.repo), args.vacancy, args.company, args.name, args.cls,
                                            args.resume, args.set, not args.no_build)
            return cmd_eval_add(Path(args.repo), args.runs, args.set, args.name)
        if args.command == "run":
            if args.repeat < 1 or args.jobs < 1:
                parser.error("--repeat and --jobs must be at least 1")
            return cmd_eval_run(Path(args.repo), args.set, args.steps, args.models, args.executor, args.repeat,
                                args.jobs, args.cases, args.baseline, args.out)
        if args.command == "report":
            return cmd_eval_report(args.results, args.baseline)
        if args.command in ("judge", "calibrate-judge"):
            if args.jobs < 1 or args.timeout < 1:
                parser.error("--jobs and --timeout must be at least 1")
            if args.command == "judge":
                return cmd_eval_judge(Path(args.repo), args.results, args.judge, args.judge_model, args.jobs,
                                      args.timeout)
            return cmd_eval_calibrate_judge(Path(args.repo), args.results, args.judge, args.judge_model, args.jobs,
                                            args.timeout, args.all_spoils)
        parser.groups["eval"].print_help()
        return 2
    if args.group == "login":
        login(Path(args.repo))
        print("signed in")
        return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
