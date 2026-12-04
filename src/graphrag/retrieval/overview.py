"""Questions about the shelf itself, which the relevance gate must not judge.

The closed-domain gate asks the reranker how well the best passage answers the
question, and refuses below `retrieval.min_relevance`. That is the right test
for "who founded Northwind?" and the wrong one for "what are these files
about?": no single passage answers a question about the whole collection, so a
reranker scores every one of them near zero, and the gate refused the first
thing a new user asks. Seen in production on 2026-12-04: five phrasings of
"what are the files about?" over a shelf of lecture slides, Qwen3-Reranker-8B
top scores 0.0001-0.002, all five refused, and the chat looked broken because a
refusal has no answer to stream.

A question that names the user's own documents is in scope by definition, and
the agent has `global_search` (community summaries) for exactly this. Whether
there is anything to say is the agent's call, not the gate's.

The test is deliberately narrow. A false positive sends an off-topic question
to the agent, so ambiguous words only count when the phrasing makes them the
user's: "the files" and "this pdf" always mean the shelf; "the notes" may be a
C major scale and "the sources" may be the Nile's, so those count only after
"my", "our", "these" or "uploaded".
"""

from __future__ import annotations

import re

# Nouns that, after any determiner, can only mean the uploaded documents.
_STRICT = (
    r"files?|documents?|docs?|slides?|slide\s*decks?|pdfs?|pptx|presentations?"
    r"|uploads?|shelf|shelves"
)
# Nouns that mean the uploads only when the phrasing says they are the user's.
_LOOSE = (
    r"notes|lectures?|materials?|papers?|readings?|chapters?|sources|attachments?"
    r"|content|contents|texts?"
)

_ANY_DET = (
    r"the|these|those|this|that|my|our|all(?:\s+(?:the|my|these|of\s+the))?"
    r"|uploaded|attached"
)
_OWN_DET = r"my|our|these|those|uploaded|attached"

# Up to two words between the determiner and the noun: "my lecture notes",
# "these two pdfs", "the uploaded files".
_GAP = r"(?:[\w'-]+\s+){0,2}?"

_DOC_REFERENCE = re.compile(
    rf"\b(?:(?:{_ANY_DET})\s+{_GAP}(?:{_STRICT})|(?:{_OWN_DET})\s+{_GAP}(?:{_LOOSE}))\b",
    re.IGNORECASE,
)

# Asking for an overview without naming the documents at all.
_OVERVIEW_ASK = re.compile(
    r"^\s*(?:please\s+|can\s+you\s+|could\s+you\s+)?"
    r"(?:summari[sz]e|give\s+(?:me\s+)?(?:an?\s+)?(?:summary|overview|outline)|overview\b)"
    r"|\bwhat(?:'?s|\s+is|\s+are)?\s+(?:this|these|it|they)\s+(?:all\s+)?about\b"
    r"|\b(?:topics?|subjects?)\s+(?:are|is)\s+(?:covered|discussed|included)\b",
    re.IGNORECASE,
)

# Arabic nouns carry their own definite article (ال), so the noun alone already
# says "the files".
_ARABIC = re.compile(
    "الملفات|الملف|المستندات|المستند|الوثائق|الوثيقة|الشرائح|المحاضرات|المحاضرة"
)


def about_the_shelf(question: str) -> bool:
    """True when the question is about the user's documents as a whole."""
    q = question or ""
    return bool(_DOC_REFERENCE.search(q) or _OVERVIEW_ASK.search(q) or _ARABIC.search(q))
