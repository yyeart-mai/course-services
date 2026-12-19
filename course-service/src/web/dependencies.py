from collections.abc import Awaitable, Callable
from typing import Annotated, cast
from uuid import UUID

import jwt
from fastapi import Depends, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.application.ports import UnitOfWork, UnitOfWorkFactory
from src.core.config import Settings, get_settings
from src.core.roles import Role
from src.domain.courses import Principal
from src.infrastructure.redis_store import RedisCatalog, retry_after
from src.infrastructure.uow import SqlAlchemyUnitOfWork
from src.web.errors import ApiError

bearer = HTTPBearer(auto_error=False, scheme_name="bearerAuth")

__all__ = ["Principal"]


async def get_principal(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None,
        Security(bearer),
    ],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Principal:
    if credentials is None:
        raise ApiError(401, "TOKEN_MISSING", "Token is missing")

    try:
        claims = jwt.decode(
            credentials.credentials,
            settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            options={"require": ["sub", "exp"]},
        )
        user_id = UUID(claims["sub"])
        role = Role(claims["role"])

    except jwt.ExpiredSignatureError as e:
        raise ApiError(401, "TOKEN_EXPIRED", "Token is expired") from e

    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError) as e:
        raise ApiError(401, "TOKEN_INVALID", "Token is invalid") from e

    return Principal(id=user_id, role=role)


def get_cache(request: Request) -> RedisCatalog | None:
    redis = getattr(request.app.state, "redis", None)
    if redis is None or (request.method == "GET" and not get_settings().cache_enabled):
        return None

    return RedisCatalog(redis)


Cache = Annotated[RedisCatalog | None, Depends(get_cache)]


async def limited_principal(
    request: Request,
    principal: Annotated[Principal, Depends(get_principal)],
) -> Principal:
    redis = getattr(request.app.state, "redis", None)
    if redis is not None:
        wait = await retry_after(redis, principal.id, get_settings().rate_limit)
        if wait:
            raise ApiError(429, "RATE_LIMITED", "Too many requests", retry_after=wait)

    return principal


def require_roles(*allowed: Role) -> Callable[[Principal], Awaitable[Principal]]:
    async def check(
        principal: Annotated[Principal, Depends(limited_principal)],
    ) -> Principal:
        if principal.role not in allowed:
            raise ApiError(403, "ACCESS_DENIED", "No access to this operation")

        return principal

    return check


def get_uow_factory(request: Request) -> UnitOfWorkFactory:
    factory = cast(async_sessionmaker[AsyncSession], request.app.state.session_factory)

    def get_uow() -> UnitOfWork:
        return SqlAlchemyUnitOfWork(factory)

    return get_uow
