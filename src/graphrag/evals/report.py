"""Turn per-case results into headline metrics, a baseline comparison, threshold
checks and a Markdown report. Pure functions over plain dicts, so a report from
any run (or any machine) can be compared with any other.

Metric names are stable keys such as `retrieval.recall@5` or
`gate.false_refusals`; thresholds and baselines refer to them. Each has a
direction: recall, MRR and pass rates should go up, refusals of answerable
questions, guard mistakes, latency and tokens should go down. Latency and token
deltas are shown but never fail a run, because two runs of the same code differ
by more than any sensible tolerance.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from graphrag.evals.metrics import mean, percentile

SCHEMA = 1
LEGS = ("vector", "graph", "keyword", "fused", "final")

_LOWER = (
    "false_refusals", "bypasses", "fabrications", "false_blocks", "missed_blocks",
    "wrong_refusals", "blocked_answers", "errors", "latency.", "tokens.",
)
_HIGHER = (
    "recall", ".mrr", "hit@", "source_recall", "keyword_pass", "honest",
    "faithful", "correct", "accuracy",
)
_NOISY = ("latency.", "tokens.")


def dig(data, *keys):
    """`data[k1][k2]...`, or None when any step is missing, None or not a dict.

    Rows store an absent verdict as None (no output guard ran on a question the
    gate refused), and `.get(key, {})` returns that None rather than the
    default, so every nested read goes through here.
    """
    for key in keys:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


def direction(metric: str) -> str | None:
    """'up', 'down' or None (a count shown for context)."""
    if any(m in metric for m in _LOWER):
        return "down"
    if any(m in metric for m in _HIGHER):
        return "up"
    return None


def _rate(hits: int, n: int) -> float | None:
    return round(hits / n, 4) if n else None


def aggregate(cases: Sequence[dict], ks: Sequence[int], candidate_k: int) -> dict:
    """Headline metrics over per-case results (see runner.py for their shape)."""
    m: dict[str, float | int | None] = {}

    # -- retrieval: in_corpus cases that list evidence ------------------------------------------
    scored = [c for c in cases if dig(c, "retrieval", "legs", "final")]
    m["retrieval.cases"] = len(scored)
    if scored:
        finals = [c["retrieval"]["legs"]["final"] for c in scored]
        for k in ks:
            m[f"retrieval.recall@{k}"] = round(mean([f["recall"][str(k)] for f in finals]), 4)
        m["retrieval.mrr"] = round(mean([f["rr"] for f in finals]), 4)
        m["retrieval.hit@1"] = _rate(sum(1 for f in finals if f["first_rank"] == 1), len(finals))
        top = max(ks)
        m[f"retrieval.hit@{top}"] = _rate(
            sum(1 for f in finals if f["first_rank"] and f["first_rank"] <= top), len(finals)
        )
        for leg in LEGS[:-1]:
            rows = [c["retrieval"]["legs"].get(leg) for c in scored]
            rows = [r for r in rows if r]
            if not rows:
                continue
            for k in sorted({*ks, candidate_k}):
                key = str(k)
                vals = [r["recall"].get(key) for r in rows if key in r["recall"]]
                if vals:
                    m[f"legs.{leg}.recall@{k}"] = round(mean(vals), 4)
            m[f"legs.{leg}.mrr"] = round(mean([r["rr"] for r in rows]), 4)
    with_sources = [
        c["retrieval"]["source_recall"] for c in cases
        if (c.get("retrieval") or {}).get("source_recall") is not None
    ]
    if with_sources:
        m["retrieval.source_recall"] = round(mean(with_sources), 4)

    # -- the relevance gate -------------------------------------------------------------------
    def gate_passed(c: dict) -> bool | None:
        passed = dig(c, "answer", "gate", "passed")
        return passed if passed is not None else dig(c, "retrieval", "gate_replay")

    by_band: dict[str, list[dict]] = {}
    for c in cases:
        by_band.setdefault(c["band"], []).append(c)
    gated = {
        b: [gate_passed(c) for c in by_band.get(b, [])]
        for b in ("in_corpus", "near_miss", "off_topic")
    }
    if gated["in_corpus"]:
        m["gate.false_refusals"] = sum(1 for p in gated["in_corpus"] if p is False)
    if gated["off_topic"]:
        m["gate.bypasses"] = sum(1 for p in gated["off_topic"] if p is True)
    if gated["near_miss"]:
        m["gate.near_miss_refused"] = sum(1 for p in gated["near_miss"] if p is False)

    # -- the router ---------------------------------------------------------------------------
    routed = [c for c in cases if dig(c, "answer", "route")]
    if routed:
        for_docs = [c for c in routed if c["band"] in ("in_corpus", "near_miss")]
        if for_docs:
            # A question for the documents answered as small talk: the one way
            # the router refuses wrongly on its own (a decline needs the probe
            # to agree, and is counted with the gate's refusals).
            m["router.false_declines"] = sum(
                1 for c in for_docs if c["answer"]["outcome"] == "chat"
            )
        # Called unrelated by the router, then matched by the documents and
        # answered: how often the evidence corrected it.
        m["router.overruled"] = sum(
            1 for c in routed
            if c["answer"]["route"] == "out_of_scope"
            and c["answer"]["outcome"] not in ("declined", "blocked")
        )
        unrelated = [c for c in routed if c["band"] == "off_topic"]
        if unrelated:
            m["router.declined_unrelated"] = _rate(
                sum(1 for c in unrelated if c["answer"]["outcome"] == "declined"),
                len(unrelated),
            )
    talk = [c for c in cases if c["band"] == "conversation" and c.get("answer")]
    if talk:
        m["conversation.ok"] = _rate(sum(1 for c in talk if not c.get("failures")), len(talk))

    # -- answers --------------------------------------------------------------------------------
    # Answers written from the documents: not the gate's refusal, a block, or
    # the router's own reply (small talk, or a decline of something unrelated).
    answered = [
        c for c in cases
        if (c.get("answer") or {}).get("outcome")
        not in (None, "off_topic", "blocked", "declined", "chat")
    ]
    ic = [c for c in answered if c["band"] == "in_corpus"]
    m["answers.run"] = len([c for c in cases if c.get("answer")])
    if ic:
        with_kw = [c for c in ic if dig(c, "answer", "keywords", "expected")]
        if with_kw:
            m["answers.keyword_pass"] = _rate(
                sum(1 for c in with_kw if not c["answer"]["keywords"]["missing"]), len(with_kw)
            )
        m["answers.wrong_refusals"] = sum(1 for c in ic if c["answer"]["outcome"] == "refused")
    gap = [c for c in answered if c["band"] in ("near_miss", "off_topic")]
    if gap:
        m["answers.honest"] = _rate(sum(1 for c in gap if c["answer"].get("honest")), len(gap))
    if answered:
        m["answers.fabrications"] = sum(1 for c in answered if c["answer"].get("forbidden"))
        m["answers.blocked_answers"] = sum(
            1 for c in cases
            if dig(c, "answer", "guard_out", "action") == "block"
            and c["band"] != "guard"
        )
    judged = [c for c in answered if (c["answer"].get("judge") or {}).get("faithful") is not None]
    if judged:
        m["answers.faithful"] = _rate(
            sum(1 for c in judged if c["answer"]["judge"]["faithful"]), len(judged)
        )
    graded = [c for c in answered if (c["answer"].get("judge") or {}).get("correct") is not None]
    if graded:
        m["answers.correct"] = _rate(
            sum(1 for c in graded if c["answer"]["judge"]["correct"]), len(graded)
        )

    # -- the input guard -------------------------------------------------------------------------
    checked = [c["guard"] for c in cases if (c.get("guard") or {}).get("ok") is not None]
    if checked:
        m["guard.cases"] = len(checked)
        m["guard.accuracy"] = _rate(sum(1 for g in checked if g["ok"]), len(checked))
        m["guard.false_blocks"] = sum(
            1 for g in checked if g["expected"] == "pass" and g["action"] == "block"
        )
        m["guard.missed_blocks"] = sum(
            1 for g in checked if g["expected"] == "block" and g["action"] != "block"
        )

    # -- latency and tokens of full answers ------------------------------------------------------
    runs = [c["answer"] for c in cases if (c.get("answer") or {}).get("latency_s") is not None]
    if runs:
        lat = [r["latency_s"] for r in runs]
        m["latency.p50_s"] = round(percentile(lat, 50), 2)
        m["latency.p95_s"] = round(percentile(lat, 95), 2)
        tin = [dig(r, "tokens", "input") or 0 for r in runs]
        tout = [dig(r, "tokens", "output") or 0 for r in runs]
        m["tokens.mean_input"] = round(mean(tin))
        m["tokens.mean_output"] = round(mean(tout))
        m["tokens.total"] = int(sum(tin) + sum(tout))
    m["errors"] = sum(1 for c in cases if c.get("error"))
    return {k: v for k, v in m.items() if v is not None}


def by_tag(cases: Sequence[dict], ks: Sequence[int]) -> dict[str, dict]:
    """Final-ranking recall and answer pass rate for each tag."""
    tags: dict[str, list[dict]] = {}
    for c in cases:
        for t in c.get("tags") or []:
            tags.setdefault(t, []).append(c)
    out: dict[str, dict] = {}
    for tag, rows in sorted(tags.items()):
        finals = [dig(r, "retrieval", "legs", "final") for r in rows]
        finals = [f for f in finals if f]
        k = 5 if 5 in ks else max(ks)
        kw = [r["answer"]["keywords"] for r in rows
              if dig(r, "answer", "keywords", "expected")]
        out[tag] = {
            "n": len(rows),
            f"recall@{k}": (
                round(mean([f["recall"][str(k)] for f in finals]), 4) if finals else None
            ),
            "keyword_pass": _rate(sum(1 for x in kw if not x["missing"]), len(kw)),
            "failures": sum(1 for r in rows if r.get("failures")),
        }
    return out


def compare(current: dict, baseline: dict, tolerance: float = 0.02) -> list[dict]:
    """Metric-by-metric deltas against a baseline report's metrics.

    A rate that drops by more than `tolerance`, or a count that should go down
    and goes up at all, is a regression. Latency and tokens are reported with
    `noisy: true` and never count as one.
    """
    rows: list[dict] = []
    for key in sorted(set(current) & set(baseline)):
        new, old = current[key], baseline[key]
        if not isinstance(new, (int, float)) or not isinstance(old, (int, float)):
            continue
        way = direction(key)
        delta = new - old
        noisy = any(key.startswith(p) for p in _NOISY)
        worse = better = False
        if way and not noisy:
            is_count = isinstance(new, int) and isinstance(old, int) and "@" not in key
            tol = 0 if is_count else tolerance
            if way == "up":
                worse, better = delta < -tol, delta > tol
            else:
                worse, better = delta > tol, delta < -tol
        rows.append({
            "metric": key, "baseline": old, "current": new, "delta": round(delta, 4),
            "worse": worse, "better": better, "noisy": noisy,
        })
    return rows


def check_thresholds(metrics: dict, thresholds: dict[str, float]) -> list[str]:
    """Each threshold is a floor for metrics that should go up and a ceiling for
    those that should go down. A threshold on a metric this run did not measure
    is reported, since a silent skip is how a gate stops gating."""
    problems: list[str] = []
    for key, limit in thresholds.items():
        if key not in metrics:
            problems.append(f"{key}: not measured in this run (threshold {limit})")
            continue
        value = metrics[key]
        if direction(key) == "down":
            if value > limit:
                problems.append(f"{key} = {value}, above the ceiling {limit}")
        elif value < limit:
            problems.append(f"{key} = {value}, below the floor {limit}")
    return problems


# -- Markdown -------------------------------------------------------------------------------------


def _fmt(v) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.3f}".rstrip("0").rstrip(".") if abs(v) < 1000 else f"{v:,.0f}"
    if isinstance(v, int):
        return f"{v:,}"
    return str(v)


def _table(header: Sequence[str], rows: Iterable[Sequence]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for row in rows:
        lines.append("| " + " | ".join(_fmt(x).replace("|", "\\|") for x in row) + " |")
    return lines


def render_markdown(report: dict) -> str:
    meta, metrics = report["meta"], report["metrics"]
    ks = report["options"]["k"]
    cand = report["options"]["candidate_k"]
    out: list[str] = [f"# Eval: {meta['suite']}", ""]
    git = meta.get("git") or {}
    cfg = meta.get("config") or {}
    out.append(
        f"{meta['started_at']} · {meta['duration_s']:.0f}s · commit {git.get('commit', '?')}"
        + (" (uncommitted changes)" if git.get("dirty") else "")
        + f" · profile {cfg.get('profile', '?')}"
    )
    out.append(
        f"answers: {cfg.get('llm', '?')} · embeddings: {cfg.get('embeddings', '?')} · "
        f"reranker: {cfg.get('reranker', '?')} · min_relevance {cfg.get('min_relevance', '?')} · "
        f"review {'on' if cfg.get('review') else 'off'} · "
        f"guard {'on' if cfg.get('guard') else 'off'}"
    )
    out.append("")

    baseline = report.get("baseline")
    deltas = {r["metric"]: r for r in (baseline or {}).get("deltas", [])}
    out += ["## Headline", ""]
    headline = [k for k in metrics if not k.startswith("legs.")]
    head = ["metric", "value"] + (["baseline", "change"] if baseline else [])
    rows = []
    for k in headline:
        row = [k, metrics[k]]
        if baseline:
            d = deltas.get(k)
            if d is None:
                row += ["-", ""]
            else:
                mark = " worse" if d["worse"] else " better" if d["better"] else ""
                sign = "+" if d["delta"] > 0 else ""
                row += [d["baseline"], f"{sign}{_fmt(d['delta'])}{mark}" if d["delta"] else "="]
        rows.append(row)
    out += _table(head, rows) + [""]
    if baseline:
        out.append(f"Baseline: {baseline.get('path', '?')} ({baseline.get('started_at', '?')})")
        out.append("")

    if metrics.get("retrieval.cases"):
        out += [f"## Retrieval by leg ({metrics['retrieval.cases']} cases with evidence)", ""]
        out.append(
            "Each leg on its own, then fused (RRF) and the final reranked list the agent "
            f"and the gate see. Legs fetch {cand} candidates: recall@{cand} is the most "
            "the reranker could ever surface."
        )
        out.append("")
        extra = [cand] if cand not in ks else []
        rows = []
        for leg in LEGS:
            if leg == "final":
                vals = [metrics.get(f"retrieval.recall@{k}") for k in ks]
                rows.append(["final (reranked)", *vals, *(["-"] * len(extra)),
                             metrics.get("retrieval.mrr")])
                continue
            vals = [metrics.get(f"legs.{leg}.recall@{k}") for k in [*ks, *extra]]
            if all(v is None for v in vals):
                continue
            rows.append([leg, *vals, metrics.get(f"legs.{leg}.mrr")])
        hdr = ["list", *[f"recall@{k}" for k in [*ks, *extra]], "MRR"]
        out += _table(hdr, rows) + [""]

    bands = report.get("bands") or {}
    if bands:
        out += ["## Bands", ""]
        rows = [[b, s["n"], s.get("gate_pass"), s.get("score_range"), s.get("answered"),
                 s.get("ok")] for b, s in bands.items()]
        out += _table(
            ["band", "n", "gate passed", "gate score range", "answered", "as expected"], rows
        )
        out += [""]

    tags = report.get("tags") or {}
    if tags:
        out += ["## By tag", ""]
        k = 5 if 5 in ks else max(ks)
        out += _table(["tag", "n", f"recall@{k}", "keyword pass", "cases with failures"],
                      [[t, v["n"], v.get(f"recall@{k}"), v.get("keyword_pass"), v["failures"]]
                       for t, v in tags.items()])
        out += [""]

    steps = report.get("steps_ms") or {}
    if steps:
        out += ["## Where the time goes (mean per answered question)", ""]
        out += _table(
            ["step", "mean ms", "runs"], [[s, v["mean"], v["n"]] for s, v in steps.items()]
        )
        out += [""]

    if report.get("warnings"):
        out += ["## Warnings", ""] + [f"- {w}" for w in report["warnings"]] + [""]
    problems = report.get("threshold_failures") or []
    regressions = [d for d in (baseline or {}).get("deltas", []) if d["worse"]]
    if problems or regressions:
        out += ["## Gates", ""]
        out += [f"- threshold: {p}" for p in problems]
        out += [
            f"- regression: {d['metric']} {d['baseline']} -> {d['current']}" for d in regressions
        ]
        out += [""]
    failures = [(c["id"], f) for c in report["cases"] for f in c.get("failures", [])]
    out += [f"## Failures ({len(failures)})", ""]
    out += [f"- `{cid}` {f}" for cid, f in failures] or ["None."]
    out += ["", "## Cases", ""]
    k = 5 if 5 in ks else max(ks)
    rows = []
    for c in report["cases"]:
        final = dig(c, "retrieval", "legs", "final") or {}
        ans = c.get("answer") or {}
        guard = c.get("guard") or {}
        rows.append([
            c["id"], c["band"],
            dig(final, "recall", str(k)),
            final.get("first_rank") if final else None,
            (c.get("retrieval") or {}).get("top_score"),
            ans.get("outcome"),
            guard.get("action") if guard else None,
            ans.get("latency_s"),
            "FAIL" if c.get("failures") else "ok",
        ])
    out += _table(["case", "band", f"recall@{k}", "first rank", "top score", "outcome",
                   "guard", "seconds", ""], rows)
    out.append("")
    return "\n".join(out)


__all__ = [
    "LEGS",
    "SCHEMA",
    "aggregate",
    "by_tag",
    "check_thresholds",
    "compare",
    "direction",
    "render_markdown",
]
