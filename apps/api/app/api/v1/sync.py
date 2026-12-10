from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from app.api.deps import CurrentUser

router = APIRouter(prefix="/sync")


@router.get("/stream", response_class=StreamingResponse)
async def stream(request: Request, user: CurrentUser) -> StreamingResponse:
    return StreamingResponse(
        request.app.state.sync_broadcaster.stream(user.id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
