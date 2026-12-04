"""Конвейер «сайт → скан → письмо»: две точки утверждения оператором."""
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import OutreachMessage, OutreachStatus
from app.outreach import service
from app.schemas import (
    DomainApproveIn,
    DraftsGenerateIn,
    IdsIn,
    MessageApproveIn,
    MessageApproveItem,
    OutreachMessageOut,
    ResolveEnqueueIn,
)

router = APIRouter(prefix="/api/outreach", tags=["outreach"])


@router.get("/summary")
async def get_summary(session: AsyncSession = Depends(get_session)) -> dict:
    return await service.summary(session)


@router.post("/resolve", status_code=status.HTTP_202_ACCEPTED)
async def enqueue_resolve(payload: ResolveEnqueueIn, session: AsyncSession = Depends(get_session)) -> dict:
    """Следующие N кандидатов по Company Score — в очередь поиска сайта."""
    return {"queued": await service.enqueue_resolution(session, payload.limit)}


@router.post("/domains/approve")
async def approve_domains(payload: DomainApproveIn, session: AsyncSession = Depends(get_session)) -> dict:
    results = await service.approve_domains(session, [(item.candidate_id, item.url) for item in payload.items])
    return {"approved": sum(r["ok"] for r in results), "results": results}


@router.post("/domains/reject")
async def reject_domains(payload: IdsIn, session: AsyncSession = Depends(get_session)) -> dict:
    return {"rejected": await service.reject_domains(session, payload.ids)}


@router.post("/drafts/generate")
async def generate_drafts(payload: DraftsGenerateIn, session: AsyncSession = Depends(get_session)) -> dict:
    return {"created": await service.generate_drafts(session, payload.limit)}


@router.get("/messages", response_model=list[OutreachMessageOut])
async def list_messages(
    status_filter: OutreachStatus | None = Query(None, alias="status"),
    limit: int = Query(200, ge=1, le=1000),
    session: AsyncSession = Depends(get_session),
) -> list[OutreachMessage]:
    stmt = select(OutreachMessage).order_by(OutreachMessage.id.desc()).limit(limit)
    if status_filter is not None:
        stmt = stmt.where(OutreachMessage.status == status_filter)
    return list((await session.execute(stmt)).scalars())


@router.patch("/messages/{message_id}", response_model=OutreachMessageOut)
async def edit_message(
    message_id: int, payload: MessageApproveItem, session: AsyncSession = Depends(get_session)
) -> OutreachMessage:
    message = await session.get(OutreachMessage, message_id)
    if message is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "письмо не найдено")
    if message.status not in (OutreachStatus.DRAFT, OutreachStatus.FAILED):
        raise HTTPException(status.HTTP_409_CONFLICT, "менять можно только черновик")
    for key in ("to_email", "subject", "body"):
        value = (getattr(payload, key) or "").strip()
        if value:
            setattr(message, key, value)
    await session.commit()
    await session.refresh(message)
    return message


@router.post("/messages/approve")
async def approve_messages(payload: MessageApproveIn, session: AsyncSession = Depends(get_session)) -> dict:
    return {"approved": await service.approve_messages(session, [item.model_dump() for item in payload.items])}


@router.post("/messages/discard")
async def discard_messages(payload: IdsIn, session: AsyncSession = Depends(get_session)) -> dict:
    return {"discarded": await service.discard_messages(session, payload.ids)}
