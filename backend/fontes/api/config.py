from fastapi import APIRouter, Request

from fontes.api.schemas import ConfigOut
from fontes.application.asking import AskService

router = APIRouter(tags=["config"])


@router.get("/config")
async def get_config(request: Request) -> ConfigOut:
    ask: AskService = request.app.state.ask
    return ConfigOut(
        demo=request.app.state.demo,
        provider=ask.provider,
        model=ask.model,
        question_max_chars=request.app.state.question_max_chars,
    )
