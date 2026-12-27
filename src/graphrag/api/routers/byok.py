"""Your own model key: save, test, switch on and off, remove.

Every route needs a signed-in user, and every one of them answers about that
user's key only — there is no id in any path to guess. The key goes in and
never comes back out: reads return the provider, model, base URL and the last
four characters.

Tests are real calls billed to the user's provider account, so they are
rate-limited per user (`byok.test_rate_limit`), and a save that runs a test
counts as one.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from graphrag.api.deps import AuthUser, get_container, get_current_user
from graphrag.api.ratelimit import hit_or_raise
from graphrag.api.schemas import (
    Acknowledged,
    LLMKeyInfo,
    LLMKeySave,
    LLMKeySaved,
    LLMKeyState,
    LLMKeyTestResult,
    LLMKeyToggle,
    LLMKeyUsage,
    LLMProviderOption,
)
from graphrag.byok import PRESETS, ByokError, ByokService, KeyView
from graphrag.container import Container
from graphrag.core.logging import get_logger

router = APIRouter(prefix="/auth/llm-key", tags=["auth"])
log = get_logger(__name__)


def get_byok(request: Request) -> ByokService:
    service = getattr(request.app.state, "byok", None)
    if service is None:  # pragma: no cover - create_app always sets it
        raise HTTPException(status_code=503, detail="Own model keys are not available.")
    return service


def _info(view: KeyView) -> LLMKeyInfo:
    return LLMKeyInfo(
        provider=view.provider,
        base_url=view.base_url,
        model=view.model,
        key_hint=view.key_hint,
        enabled=view.enabled,
        last_used_at=view.last_used_at.isoformat() if view.last_used_at else None,
        last_error=view.last_error,
        updated_at=view.updated_at.isoformat() if view.updated_at else None,
    )


def _fail(exc: ByokError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.as_detail())


def _throttle(request: Request, container: Container, user: AuthUser) -> None:
    hit_or_raise(
        request, "byok_test", container.settings.byok.test_rate_limit, str(user.user_id),
        "Too many key tests. Try again in {wait} seconds.",
    )


@router.get("", response_model=LLMKeyState)
async def get_key(
    user: AuthUser = Depends(get_current_user),
    byok: ByokService = Depends(get_byok),
) -> LLMKeyState:
    """The account page's whole view: can I bring a key, which providers, what
    is saved, and what has it spent."""
    providers = [
        LLMProviderOption(
            id=p.id, label=p.label, base_url=p.base_url,
            example_model=p.example_model, note=p.note,
        )
        for p in PRESETS
    ]
    if not byok.available:
        return LLMKeyState(available=False, reason=byok.unavailable_reason, providers=providers)
    try:
        view = await byok.view(user.user_id)
    except ByokError as exc:
        return LLMKeyState(available=False, reason=str(exc), providers=providers)
    try:
        usage = await byok.usage(user.user_id)
    except Exception as exc:  # the meters are a nicety; the settings must load
        log.warning("byok_usage_failed", error=str(exc))
        usage = {}
    return LLMKeyState(
        available=True,
        providers=providers,
        key=_info(view) if view else None,
        usage=LLMKeyUsage(**usage),
    )


@router.put("", response_model=LLMKeySaved)
async def save_key(
    payload: LLMKeySave,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    byok: ByokService = Depends(get_byok),
    container: Container = Depends(get_container),
) -> LLMKeySaved:
    """Save (or replace) your key. Tested first unless `test` is false; a key
    that fails the test is not stored."""
    try:
        candidate = await byok.candidate(
            user.user_id, provider=payload.provider, base_url=payload.base_url,
            model=payload.model, api_key=payload.api_key,
        )
        result = None
        if payload.test:
            _throttle(request, container, user)
            tested = await byok.test(candidate)
            result = LLMKeyTestResult(
                ok=tested.ok, latency_ms=tested.latency_ms, message=tested.message
            )
        view = await byok.save(candidate, enabled=payload.enabled)
    except ByokError as exc:
        raise _fail(exc) from None
    return LLMKeySaved(key=_info(view), test=result)


@router.post("/test", response_model=LLMKeyTestResult)
async def test_key(
    request: Request,
    payload: LLMKeySave | None = None,
    user: AuthUser = Depends(get_current_user),
    byok: ByokService = Depends(get_byok),
    container: Container = Depends(get_container),
) -> LLMKeyTestResult:
    """Test a key without saving it, or — with no body — the saved one."""
    try:
        if payload is None:
            view = await byok.view(user.user_id)
            if view is None:
                raise ByokError("There is no saved key to test.", status=404)
            candidate = await byok.candidate(
                user.user_id, provider=view.provider, base_url=view.base_url,
                model=view.model, api_key=None,
            )
        else:
            candidate = await byok.candidate(
                user.user_id, provider=payload.provider, base_url=payload.base_url,
                model=payload.model, api_key=payload.api_key,
            )
        _throttle(request, container, user)
        tested = await byok.test(candidate)
    except ByokError as exc:
        if payload is None and exc.code == "byok_test_failed":
            await byok.note_outcome(user.user_id, str(exc))
        raise _fail(exc) from None
    if payload is None:
        await byok.note_outcome(user.user_id, None)
    return LLMKeyTestResult(ok=True, latency_ms=tested.latency_ms, message=tested.message)


@router.patch("", response_model=LLMKeyInfo)
async def toggle_key(
    payload: LLMKeyToggle,
    user: AuthUser = Depends(get_current_user),
    byok: ByokService = Depends(get_byok),
) -> LLMKeyInfo:
    """Switch between your key and the server's models without deleting it."""
    try:
        view = await byok.set_enabled(user.user_id, payload.enabled)
    except ByokError as exc:
        raise _fail(exc) from None
    if view is None:
        raise HTTPException(status_code=404, detail="There is no saved key.")
    return _info(view)


@router.delete("", response_model=Acknowledged)
async def delete_key(
    user: AuthUser = Depends(get_current_user),
    byok: ByokService = Depends(get_byok),
) -> Acknowledged:
    """Remove your key from this server. Revoking it at your provider as well
    is the only way to be sure no copy of it can ever be used again."""
    try:
        removed = await byok.delete(user.user_id)
    except ByokError as exc:
        raise _fail(exc) from None
    if not removed:
        raise HTTPException(status_code=404, detail="There is no saved key.")
    return Acknowledged(message="Key removed. Questions now use this server's models.")
