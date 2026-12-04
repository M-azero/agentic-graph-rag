"""Rerankers order candidate chunks by true relevance to the query.

Three shapes, because no single backend covers every setup:
  cross_encoder  local Hugging Face model, scores all pairs in one batched pass
  ollama/…       any chat model, scoring pairs one at a time (see LLMReranker)
  cohere/voyage/deepinfra  hosted rerank endpoints

`deepinfra` is both: its reranker models (Qwen3-Reranker, Nemotron Rerank) go
to the hosted rerank endpoint, and any other DeepInfra model is a chat model
driven as a generative reranker. The model name decides — see `_is_rerank_model`.
"""

from __future__ import annotations

import abc
import re
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

from graphrag.config.settings import RerankCfg, Secrets
from graphrag.core.errors import ConfigError, ProviderError
from graphrag.core.logging import get_logger
from graphrag.core.messages import content_to_text
from graphrag.core.types import RetrievedChunk
from graphrag.llm.factory import build_chat_chain
from graphrag.usage.meter import meter_config

log = get_logger(__name__)

_SCORE_RE = re.compile(r"\d+(?:\.\d+)?")
# DeepInfra's native inference endpoint — rerank is not on its OpenAI-compatible
# path. Body: {"queries": [q], "documents": [...]}; reply: {"scores": [...]},
# one 0-1 relevance probability per document, in input order.
DEEPINFRA_INFERENCE_URL = "https://api.deepinfra.com/v1/inference/"
# Chat providers that can be driven as a generative reranker.
_LLM_PROVIDERS = (
    "ollama", "anthropic", "openai", "gemini", "deepseek", "qwen", "deepinfra",
)

# Stamped on every returned chunk. False means the scores are raw retrieval
# similarities rather than calibrated relevance, which `retrieval.min_relevance`
# must not be compared against — see `graphrag.api.routers.query`.
CALIBRATED = "rerank_calibrated"
# Stamped alongside it: which reranker actually produced the scores. A chain
# names only what it COULD use; this names the link that answered, which is what
# tells a Cohere score from a generative 0-10 grade after the fact.
RERANKED_BY = "reranked_by"


def _mark(chunks: list[RetrievedChunk], calibrated: bool) -> list[RetrievedChunk]:
    for chunk in chunks:
        chunk.metadata[CALIBRATED] = calibrated
    return chunks


class Reranker(abc.ABC):
    # True when `rerank` returns scores on the 0-1 relevance scale the
    # closed-domain gate is calibrated against.
    calibrated: bool = True

    @abc.abstractmethod
    def rerank(self, query: str, chunks: list[RetrievedChunk], top_k: int) -> list[RetrievedChunk]:
        ...


class NoOpReranker(Reranker):
    # Passes retrieval scores straight through. Those are cosine/RRF values on
    # their own scale, not relevance.
    calibrated = False

    def rerank(self, query, chunks, top_k):
        return _mark(chunks[:top_k], False)


class CrossEncoderReranker(Reranker):
    def __init__(self, model: str) -> None:
        try:
            from sentence_transformers import CrossEncoder
        except ImportError as exc:  # pragma: no cover
            raise ProviderError(
                "rerank.provider 'cross_encoder' runs the model in-process and needs an "
                "optional extra: pip install '.[local-models]'. To rerank without it, "
                "use provider 'ollama' (any chat model), 'cohere'/'voyage', or 'none'."
            ) from exc
        self._model = CrossEncoder(model)

    def rerank(self, query, chunks, top_k):
        if not chunks:
            return []
        scores = self._model.predict([(query, c.text) for c in chunks])
        ranked = sorted(zip(chunks, scores, strict=True), key=lambda cs: cs[1], reverse=True)
        return _mark([
            RetrievedChunk(
                chunk_id=c.chunk_id, text=c.text, source=c.source,
                score=float(s), retriever=c.retriever, metadata=c.metadata,
            )
            for c, s in ranked[:top_k]
        ], True)


class LLMReranker(Reranker):
    """Generative reranking — a chat model scores each (query, document) pair.

    Ollama exposes no cross-encoder endpoint (`/api/rerank` is not a route), so
    this is how a local reranker runs on a model you've already pulled. Scoring
    is pointwise: one call per candidate, issued concurrently to hide latency,
    which makes `retrieval.candidate_k` the knob that drives cost.

    Quality depends entirely on the model returning a bare number, so `prompt`
    is config-exposed — a model that ignores it scores nothing, and those chunks
    fall back to their retrieval order rather than being dropped.

    Ordering here is sound; the ABSOLUTE values are not comparable to a rerank
    endpoint's. `_score` maps an integer 0-10 onto 0-1, so the output is eleven
    discrete points clustered at the ends, while Cohere returns a continuous
    relevance probability. Measured on identical candidates:

        query                              cohere   generative
        "Who founded Acme Robotics?"       0.8573       1.0000
        "When did Dana Ruiz leave Globex"  0.6598       0.1000
        "How do I resolve a merge conflict" 0.2671      0.0000

    The middle row is the whole problem: against `min_relevance: 0.5` those two
    numbers are opposite verdicts on the same question. So this reports itself
    UNCALIBRATED and the closed-domain gate suspends rather than compare — the
    same choice `NoOpReranker` makes, and for the same reason. Ranking still
    works, so retrieval quality is unaffected; only the refuse/answer decision
    steps aside, and it says so in the log (`relevance_gate_bypassed`).
    """

    # Not on the gate's scale. See the class docstring.
    calibrated = False

    def __init__(self, cfg: RerankCfg, secrets: Secrets) -> None:
        extra = dict(cfg.extra)
        if cfg.provider == "ollama":
            # A thinking model spends the whole token budget reasoning and
            # returns empty content — no score at all. Reasoning is also pure
            # latency for a scoring prompt (~8x measured), so off by default.
            extra.setdefault("reasoning", False)
        self.cfg = cfg
        self._llm = build_chat_chain(
            cfg.provider, cfg.model, secrets,
            fallbacks=[f for f in cfg.fallbacks if f.provider in _LLM_PROVIDERS],
            temperature=0.0, max_tokens=cfg.max_tokens, extra=extra,
        )

    def _score(self, query: str, text: str) -> float | None:
        try:
            # Metered. One call per candidate means a generative rerank is often
            # the largest single line on a question's bill — larger than the
            # answer — and it used to be invisible to the quota entirely.
            reply = self._llm.invoke(
                self.cfg.prompt.format(query=query, document=text),
                config=meter_config(),
            )
        except Exception as exc:
            log.warning("rerank_call_failed", error=str(exc), model=self.cfg.model)
            return None
        content = content_to_text(reply.content)
        match = _SCORE_RE.search(content)
        if match is None:
            log.warning("rerank_unparseable", model=self.cfg.model, reply=content[:120])
            return None
        return max(0.0, min(float(match.group()) / 10.0, 1.0))

    def rerank(self, query, chunks, top_k):
        if not chunks:
            return []
        # Each worker gets its own context copy, so the bound token meter is
        # visible inside the scoring calls — a bare `pool.map` runs them under an
        # empty context and the whole rerank goes unmetered.
        #
        # `copy_context()` is called HERE, in the submitting thread, and the
        # bound method is passed to the pool. Calling it inside the submitted
        # callable instead copies the *worker's* context, which is empty, and
        # looks identical from the outside while metering nothing. One copy per
        # candidate because a single Context cannot be entered concurrently.
        with ThreadPoolExecutor(max_workers=max(1, self.cfg.concurrency)) as pool:
            futures = [
                pool.submit(copy_context().run, self._score, query, c.text)
                for c in chunks
            ]
            scores = [f.result() for f in futures]

        pairs = list(zip(chunks, scores, strict=True))
        ranked = sorted(
            ((c, s) for c, s in pairs if s is not None), key=lambda cs: cs[1], reverse=True
        )
        # Keep unscored chunks in retrieval order behind the scored ones; a
        # flaky reply shouldn't silently drop a candidate.
        unscored = [(c, c.score) for c, s in pairs if s is None]
        if unscored:
            log.warning("rerank_partial", scored=len(ranked), unscored=len(unscored))
        # False either way. A failed rerank leaves raw retrieval values here, and
        # a SUCCESSFUL one still returns a 0-10 grade rather than the relevance
        # scale `min_relevance` is tuned on — see the class docstring. Marking a
        # working generative rerank "calibrated" was the subtle case: it handed
        # the gate plausible-looking numbers from the wrong distribution, and
        # flipped refuse/answer verdicts every time Cohere rate-limited and the
        # chain failed over to this link.
        return _mark([
            RetrievedChunk(
                chunk_id=c.chunk_id, text=c.text, source=c.source,
                score=float(s), retriever=c.retriever, metadata=c.metadata,
            )
            for c, s in (ranked + unscored)[:top_k]
        ], False)


def _is_rerank_model(provider: str, model: str) -> bool:
    """Whether a DeepInfra model is a hosted reranker rather than a chat model.

    Every reranker DeepInfra lists says so in its name (Qwen/Qwen3-Reranker-8B,
    nvidia/Nemotron-3.5-Rerank-8B-BF16), and no chat model does.
    """
    return provider == "deepinfra" and "rerank" in model.lower()


class APIReranker(Reranker):
    """Cohere / Voyage / DeepInfra rerank endpoints."""

    # Ceiling on one rerank call. It sits on the answer path, and a hung call
    # would hold the question for the HTTP client's default instead of failing
    # over to the next reranker in the chain.
    _TIMEOUT_S = 20.0

    def __init__(self, provider: str, model: str, secrets: Secrets) -> None:
        self._provider = provider
        self._model = model
        self._secrets = secrets
        self._client = None

    def _deepinfra(self, query: str, docs: list[str], top_k: int) -> list[tuple[int, float]]:
        import httpx

        if not self._secrets.deepinfra_api_key:
            raise ProviderError("DEEPINFRA_TOKEN is not set")
        if self._client is None:
            self._client = httpx.Client(timeout=self._TIMEOUT_S)
        resp = self._client.post(
            DEEPINFRA_INFERENCE_URL + self._model,
            # One query is broadcast across every document.
            json={"queries": [query], "documents": docs},
            headers={"Authorization": f"Bearer {self._secrets.deepinfra_api_key}"},
        )
        resp.raise_for_status()
        scores = resp.json().get("scores")
        if not isinstance(scores, list) or len(scores) != len(docs):
            # A short list would pair chunks with other chunks' scores.
            raise ProviderError(
                f"DeepInfra rerank returned {len(scores or [])} scores for {len(docs)} documents"
            )
        order = sorted(enumerate(scores), key=lambda p: p[1], reverse=True)
        return [(i, float(score)) for i, score in order[:top_k]]

    def rerank(self, query, chunks, top_k):
        if not chunks:
            return []
        docs = [c.text for c in chunks]
        try:
            if self._provider == "cohere":
                import cohere

                # ClientV2 — the v1 client predates the rerank-v4.0 models.
                if self._client is None:
                    self._client = cohere.ClientV2(api_key=self._secrets.cohere_api_key)
                resp = self._client.rerank(
                    model=self._model, query=query, documents=docs, top_n=top_k
                )
                order = [(r.index, r.relevance_score) for r in resp.results]
            elif self._provider == "voyage":
                import voyageai

                client = voyageai.Client(api_key=self._secrets.voyage_api_key)
                resp = client.rerank(query, docs, model=self._model, top_k=top_k)
                order = [(r.index, r.relevance_score) for r in resp.results]
            elif self._provider == "deepinfra":
                order = self._deepinfra(query, docs, top_k)
            else:
                raise ConfigError(f"Unknown rerank provider: {self._provider}")
        except ImportError as exc:  # pragma: no cover
            raise ProviderError(f"Rerank provider '{self._provider}' package missing") from exc

        return _mark([
            RetrievedChunk(
                chunk_id=chunks[i].chunk_id, text=chunks[i].text, source=chunks[i].source,
                score=float(score), retriever=chunks[i].retriever, metadata=chunks[i].metadata,
            )
            for i, score in order
        ], True)


class FallbackReranker(Reranker):
    """Try each reranker in turn; the first that answers wins.

    Reranking is not optional here the way it looks: `retrieval.min_relevance`
    refuses any question whose top score falls below it, so losing the reranker
    does not merely worsen ordering — it decides whether questions get answered
    at all. Hence a chain, and hence the last resort being a no-op that reports
    itself as uncalibrated rather than one that quietly hands the gate a
    different scale.
    """

    def __init__(self, members: list[Reranker], labels: list[str]) -> None:
        self._members = members
        self._labels = labels

    @property
    def calibrated(self) -> bool:
        return any(m.calibrated for m in self._members)

    def rerank(self, query, chunks, top_k):
        if not chunks:
            return []
        for index, member in enumerate(self._members):
            try:
                ranked = member.rerank(query, chunks, top_k)
            except Exception as exc:
                nxt = self._labels[index + 1] if index + 1 < len(self._labels) else "none"
                log.warning(
                    "rerank_failover", failed=self._labels[index], next=nxt, error=str(exc)
                )
                continue
            for chunk in ranked:
                chunk.metadata[RERANKED_BY] = self._labels[index]
            return ranked
        log.warning("rerank_unavailable", note="retrieval order only; relevance gate bypassed")
        ranked = _mark(chunks[:top_k], False)
        for chunk in ranked:
            chunk.metadata[RERANKED_BY] = "none"
        return ranked


def describe(reranker: Reranker) -> str:
    """A short name for whichever reranker is in play, for logs and the pipeline
    inspector. Deliberately not a `__str__`: it names the *chain*, which is a
    fact about how the thing was built rather than about the object."""
    if isinstance(reranker, FallbackReranker):
        return " -> ".join(reranker._labels)
    if isinstance(reranker, NoOpReranker):
        return "none"
    if isinstance(reranker, CrossEncoderReranker):
        return "cross_encoder"
    if isinstance(reranker, LLMReranker):
        return f"{reranker.cfg.provider}:{reranker.cfg.model}"
    if isinstance(reranker, APIReranker):
        return f"{reranker._provider}:{reranker._model}"
    return type(reranker).__name__


def _build_one(provider: str, model: str, cfg: RerankCfg, secrets: Secrets) -> Reranker:
    if provider == "cross_encoder":
        return CrossEncoderReranker(model)
    if provider in ("cohere", "voyage") or _is_rerank_model(provider, model):
        return APIReranker(provider, model, secrets)
    if provider in _LLM_PROVIDERS:
        return LLMReranker(cfg.model_copy(update={"provider": provider, "model": model}), secrets)
    raise ConfigError(f"Unknown rerank provider: {provider}")


def build_reranker(cfg: RerankCfg, secrets: Secrets) -> Reranker:
    if not cfg.enabled or cfg.provider == "none":
        return NoOpReranker()

    primary = _build_one(cfg.provider, cfg.model, cfg, secrets)
    if not cfg.fallbacks:
        return primary

    members = [primary]
    labels = [f"{cfg.provider}:{cfg.model}"]
    for fb in cfg.fallbacks:
        label = f"{fb.provider}:{fb.model}"
        if (fb.provider, fb.model) == (cfg.provider, cfg.model):
            continue
        try:
            members.append(_build_one(fb.provider, fb.model, cfg, secrets))
        except Exception as exc:
            # Building a reranker can fail for good reasons — cross_encoder
            # without the local-models extra, a provider whose package is
            # absent. Drop the link, keep the deployment.
            log.warning("rerank_fallback_skipped", model=label, reason=str(exc))
            continue
        labels.append(label)

    if len(members) == 1:
        return primary
    log.info("rerank_chain_ready", chain=" -> ".join(labels))
    return FallbackReranker(members, labels)
