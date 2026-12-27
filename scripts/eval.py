#!/usr/bin/env python
"""Evaluate retrieval, the relevance gate, answers and the guard against a suite.

    python scripts/eval.py                       # the bundled suite, data/eval/qa.yaml
    python scripts/eval.py --no-answers          # retrieval, gate and guard only: fast, cheap
    python scripts/eval.py --judge               # + an LLM judge for faithfulness and correctness
    python scripts/eval.py --suite data/eval-private/course/suite.yaml
    python scripts/eval.py --baseline latest     # compare with this suite's previous report
    python scripts/eval.py --strict              # exit 1 on any failure, threshold or regression
    python scripts/eval.py --band near_miss --tag security --limit 5

    python scripts/eval.py draft data/eval-private/course/docs \\
        --out data/eval-private/course/suite.yaml --questions 30

Needs the stack (Neo4j, the model backends the profile selects, and the guard
when safety is on). Each suite loads its documents into its own eval account,
once; later runs reuse them until a document or the chunking changes.

Reports go to data/eval-runs/ (ignored by git): JSON for baselines and CI,
Markdown to read. The guide is docs/EVALUATION.md.

Exit codes: 0 done, 1 --strict and something failed, 2 the run could not start.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

DEFAULT_SUITE = ROOT / "data" / "eval" / "qa.yaml"
RUNS = ROOT / "data" / "eval-runs"


def _ks(text: str) -> tuple[int, ...]:
    try:
        ks = tuple(sorted({int(x) for x in text.split(",") if x.strip()}))
    except ValueError:
        raise argparse.ArgumentTypeError("--k takes numbers, e.g. 1,3,5,8") from None
    if not ks or ks[0] < 1 or ks[-1] > 50:
        raise argparse.ArgumentTypeError("--k values must be between 1 and 50")
    return ks


def _console() -> None:
    # A Windows console piped to a file defaults to a legacy code page, and one
    # curly quote in a document title would end the run.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def run_main(argv: list[str]) -> int:
    from graphrag.evals.report import render_markdown
    from graphrag.evals.runner import (
        RunOptions,
        finalize,
        latest_report,
        report_paths,
        run_suite,
    )
    from graphrag.evals.suite import BANDS, SuiteError, load_suite

    p = argparse.ArgumentParser(description="Score a suite against the live stack.")
    p.add_argument("--suite", default=str(DEFAULT_SUITE), help="suite file (default: %(default)s)")
    p.add_argument("--no-answers", action="store_true",
                   help="skip full answers: retrieval, the gate and the guard only")
    p.add_argument("--judge", action="store_true",
                   help="LLM-judge in-corpus answers for faithfulness and correctness")
    p.add_argument("--judge-model", help="model id to judge with (from the profile's allowed list)")
    p.add_argument("--band", action="append", choices=BANDS, help="only these bands (repeatable)")
    p.add_argument("--tag", action="append", help="only cases with one of these tags (repeatable)")
    p.add_argument("--case", action="append", help="only these case ids (repeatable)")
    p.add_argument("--limit", type=int, help="at most this many cases")
    p.add_argument("--k", type=_ks, default=(1, 3, 5, 8), help="recall cut-offs (default 1,3,5,8)")
    p.add_argument("--user", default="", help="eval account (default: eval-<suite name>)")
    p.add_argument("--reingest", action="store_true", help="load every document again")
    p.add_argument("--style", default="detailed", help="answer style, as in the chat")
    p.add_argument("--baseline", help="a report .json to compare with, or 'latest'")
    p.add_argument("--tolerance", type=float, default=0.02,
                   help="how far a rate may drop before it counts as a regression")
    p.add_argument("--strict", action="store_true",
                   help="exit 1 on any case failure, threshold or regression")
    p.add_argument("--out", default=str(RUNS), help="report folder (default: %(default)s)")
    # The old script's flag. The guard band always runs now.
    p.add_argument("--guard", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args(argv)

    try:
        suite = load_suite(args.suite)
    except SuiteError as exc:
        print(f"eval: {exc}", file=sys.stderr)
        return 2

    out_dir = Path(args.out)
    baseline = baseline_path = None
    if args.baseline:
        path = (latest_report(out_dir, suite.name) if args.baseline == "latest"
                else Path(args.baseline))
        if path is None or not path.is_file():
            print(f"eval: no baseline report found ({args.baseline})", file=sys.stderr)
            return 2
        baseline, baseline_path = json.loads(path.read_text(encoding="utf-8")), str(path)

    from graphrag.container import Container

    opts = RunOptions(
        answers=not args.no_answers, judge=args.judge, judge_model=args.judge_model,
        ks=args.k, user=args.user, reingest=args.reingest,
        bands=set(args.band) if args.band else None,
        tags=set(args.tag) if args.tag else None,
        ids=set(args.case) if args.case else None,
        limit=args.limit, style=args.style, state_dir=out_dir,
    )
    try:
        report = asyncio.run(
            run_suite(Container(), suite, opts, say=lambda s: print(s, flush=True))
        )
    except KeyboardInterrupt:
        return 2
    except Exception as exc:  # the stack is down, a key is missing: say so plainly
        print(f"\neval: the run could not complete: {type(exc).__name__}: {exc}", file=sys.stderr)
        for note in getattr(exc, "__notes__", []):
            print(f"eval: {note}", file=sys.stderr)
        return 2

    finalize(report, suite.thresholds, baseline, baseline_path, args.tolerance)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path, md_path = report_paths(report, out_dir)
    json_path.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")

    m = report["metrics"]
    print("\n" + "=" * 72)
    width = max((len(k) for k in m), default=10)
    deltas = {d["metric"]: d for d in (report.get("baseline") or {}).get("deltas", [])}
    for key, value in m.items():
        line = f"{key:<{width}}  {value}"
        d = deltas.get(key)
        if d and d["delta"]:
            line += f"   ({'+' if d['delta'] > 0 else ''}{d['delta']}"
            line += ", worse)" if d["worse"] else ", better)" if d["better"] else ")"
        print(line)
    for w in report["warnings"]:
        print(f"\nwarning: {w}")
    failures = [(c["id"], f) for c in report["cases"] for f in c["failures"]]
    if failures:
        print(f"\n{len(failures)} failures:")
        for cid, f in failures:
            print(f"  - {cid}: {f}")
    gates = report["threshold_failures"] + [
        f"regression: {d['metric']} {d['baseline']} -> {d['current']}"
        for d in deltas.values() if d["worse"]
    ]
    for g in gates:
        print(f"GATE {g}")
    print(f"\nreport: {md_path}\n        {json_path}")
    return 1 if args.strict and (failures or gates) else 0


def draft_main(argv: list[str]) -> int:
    from graphrag.evals.draft import (
        chunk_documents,
        draft_cases,
        find_documents,
        pick_passages,
        relative_to,
        suite_yaml,
    )
    from graphrag.evals.runner import judge_model

    p = argparse.ArgumentParser(prog="eval.py draft",
                                description="Draft a suite from documents, for review.")
    p.add_argument("docs", nargs="+", help="files or folders of documents")
    p.add_argument("--out", required=True, help="the suite file to write")
    p.add_argument("--questions", type=int, default=30, help="roughly how many (default 30)")
    p.add_argument("--per-passage", type=int, default=2, help="questions per passage (default 2)")
    p.add_argument("--no-near-miss", action="store_true", help="skip near-miss questions")
    p.add_argument("--name", help="suite name (default: the output file's folder)")
    p.add_argument("--shelf", default="", help="one line on what the documents are about")
    p.add_argument("--model", help="model id to draft with (from the profile's allowed list)")
    p.add_argument("--force", action="store_true", help="overwrite an existing suite file")
    args = p.parse_args(argv)

    out = Path(args.out)
    if out.exists() and not args.force:
        print(f"eval: {out} exists; pass --force to overwrite it", file=sys.stderr)
        return 2
    docs = find_documents(args.docs)
    if not docs:
        print("eval: no supported documents found", file=sys.stderr)
        return 2

    from graphrag.container import Container

    container = Container()
    try:
        model, label = judge_model(container, args.model)
    except ValueError as exc:
        print(f"eval: {exc}", file=sys.stderr)
        return 2
    print(f"Splitting {len(docs)} documents as ingestion would ...")
    chunked = chunk_documents(container, docs, say=print)
    per = max(1, args.per_passage)
    passages = pick_passages(chunked, max(1, -(-args.questions // per)))
    print(f"Drafting from {len(passages)} passages with {label} ...")
    cases, dropped = asyncio.run(
        draft_cases(model, passages, per_passage=per, near_miss=not args.no_near_miss)
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    name = args.name or out.parent.name or out.stem
    documents = [relative_to(d, out.parent) for d in docs]
    out.write_text(suite_yaml(name, args.shelf, documents, cases, label), encoding="utf-8")
    kept = sum(1 for c in cases if c.get("band") != "near_miss")
    print(f"\nWrote {out}: {kept} questions, {len(cases) - kept} near-miss; "
          f"{dropped} dropped because their quote was not in the passage.")
    print("Review every case (each is tagged `drafted`), then run:\n"
          f"  python scripts/eval.py --suite {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    _console()
    if argv and argv[0] == "draft":
        return draft_main(argv[1:])
    return run_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
