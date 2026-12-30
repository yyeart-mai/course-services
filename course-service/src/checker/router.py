import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import ValidationError

from src.application import check_jobs as check_job_use_case
from src.application.ports import UnitOfWorkFactory
from src.checker.client import to_check_completion
from src.checker.schemas import CheckCompletedWebhook
from src.core.config import Settings, get_settings
from src.web.dependencies import get_uow_factory

checker_router = APIRouter(
    prefix="/webhooks",
    tags=["Checker"],
)


@checker_router.post("/check-completed")
async def check_completed(
    uow_factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> Response:
    raw = await request.body()

    secret = settings.webhook_secret.get_secret_value().encode()
    expected = hmac.new(secret, raw, "sha256").hexdigest()
    signature = request.headers.get("X-Webhook-Signature", "")

    if not hmac.compare_digest(expected.encode(), signature.encode()):
        return Response(status_code=403)

    try:
        body = CheckCompletedWebhook.model_validate_json(raw)
    except ValidationError:
        return Response(status_code=422)

    check = to_check_completion(body)

    await check_job_use_case.complete_check(uow_factory, body.job_id, check)

    return Response(status_code=200)
