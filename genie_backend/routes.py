"""FastAPI router — mount this in your existing app.

Usage in your main app:
    from backend.routes import router as genie_router
    app.include_router(genie_router, prefix="/api/genie")
"""
import os
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .genie_client import genie_query

# Default space id from env. Override per-request by passing space_id in the body.
DEFAULT_GENIE_SPACE_ID = os.environ.get("GENIE_SPACE_ID", "")

router = APIRouter(tags=["genie"])


class GenieAskRequest(BaseModel):
    question: str
    space_id: Optional[str] = None         # overrides DEFAULT_GENIE_SPACE_ID
    conversation_id: Optional[str] = None  # pass to continue a thread


class GenieAskResponse(BaseModel):
    answer: str
    sql: Optional[str] = None
    rows: list[dict] = []
    conversation_id: Optional[str] = None
    message_id: Optional[str] = None
    error: Optional[str] = None


@router.post("/ask", response_model=GenieAskResponse)
def ask(req: GenieAskRequest) -> GenieAskResponse:
    space_id = req.space_id or DEFAULT_GENIE_SPACE_ID
    if not space_id:
        raise HTTPException(
            status_code=400,
            detail="No Genie space id provided (set GENIE_SPACE_ID env or pass space_id).",
        )
    if not req.question.strip():
        raise HTTPException(status_code=400, detail="Empty question")

    result = genie_query(
        space_id=space_id,
        question=req.question,
        conversation_id=req.conversation_id,
    )
    return GenieAskResponse(**result)
