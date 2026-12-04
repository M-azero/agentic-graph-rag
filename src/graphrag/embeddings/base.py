"""Embedder interface. All embedding providers implement this."""

from __future__ import annotations

import abc
import hashlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from graphrag.config.settings import EmbeddingCfg


def embedding_space(cfg: EmbeddingCfg) -> str:
    """Names the vector space a configuration writes into.

    Everything that decides where a text lands, not just the model: the same
    model truncated to another width, or given another instruction prefix,
    writes vectors that cannot be compared with the old ones. Two places key on
    this — the embedding cache, and the marker each vector file carries so
    `scripts/reembed.py` can tell which files are stale.
    """
    space = f"{cfg.model}|{cfg.dimensions or ''}"
    if cfg.query_prefix or cfg.document_prefix:
        prefixes = f"{cfg.query_prefix}\0{cfg.document_prefix}".encode()
        space += "|" + hashlib.sha1(prefixes).hexdigest()[:12]
    return space


class Embedder(abc.ABC):
    """Turns text into vectors. Documents and queries can be embedded differently
    (some models want a 'query:' / 'passage:' prefix), which is why they are
    separate methods."""

    #: Output dimensionality. Providers set this at init.
    dim: int = 0

    @abc.abstractmethod
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        ...

    @abc.abstractmethod
    def embed_query(self, text: str) -> list[float]:
        ...
