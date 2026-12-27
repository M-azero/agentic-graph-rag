"""The evaluation harness: retrieval recall, the relevance gate, answers and the
guard, scored against a suite of questions over a known set of documents.

`suite` reads suites, `metrics` and `report` are pure scoring, `runner` drives
the live stack, and `draft` turns a folder of documents into a suite to review.
The command line is scripts/eval.py; the guide is docs/EVALUATION.md.
"""

from graphrag.evals.metrics import admits_absence, normalize, score_ranking, source_recall
from graphrag.evals.suite import BANDS, Case, Suite, SuiteError, load_suite

__all__ = [
    "BANDS",
    "Case",
    "Suite",
    "SuiteError",
    "admits_absence",
    "load_suite",
    "normalize",
    "score_ranking",
    "source_recall",
]
