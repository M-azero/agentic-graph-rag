"""The facts behind the privacy policy and terms pages. Public: the pages
are read before anyone signs up (and by Google, checking the app's policy)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response

from graphrag.api.deps import get_container
from graphrag.container import Container
from graphrag.legal import LegalFacts, legal_facts

router = APIRouter(tags=["legal"])


@router.get("/legal", response_model=LegalFacts)
async def legal(response: Response, container: Container = Depends(get_container)) -> LegalFacts:
    response.headers["Cache-Control"] = "public, max-age=300"
    return legal_facts(container.settings, container.secrets)
