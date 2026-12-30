import asyncio
from uuid import UUID, uuid4

import httpx

from src.checker.client import call_checker
from src.core.config import get_settings

SUBMISSION_ID = UUID("33333333-3333-4333-8333-333333333333")
REPOSITORY_URL = "https://example.com/student/repository"


async def main() -> None:
    settings = get_settings()
    url = str(settings.checker_url)

    async with httpx.AsyncClient(timeout=settings.checker_timeout_seconds) as client:
        job_id = uuid4()
        await call_checker(client, url, job_id, SUBMISSION_ID, REPOSITORY_URL)
        await call_checker(client, url, job_id, SUBMISSION_ID, REPOSITORY_URL)
        print("Первичный и повторный запросы приняты (202)")

        try:
            await call_checker(
                client, f"{url}?fail=true", uuid4(), SUBMISSION_ID, REPOSITORY_URL
            )
        except httpx.HTTPStatusError as exc:
            print("Ошибка HTTP:", exc.response.status_code)

        await call_checker(
            client, f"{url}?delay_seconds=1", uuid4(), SUBMISSION_ID, REPOSITORY_URL
        )
        print("Запрос с задержкой доставки принят (202)")


if __name__ == "__main__":
    asyncio.run(main())
