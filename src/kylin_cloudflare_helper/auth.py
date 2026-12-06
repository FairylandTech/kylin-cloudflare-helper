import hmac

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .errors import AppError

_bearer = HTTPBearer(auto_error=False, description="Access Token issued to the calling platform")


async def require_access_token(
    request: Request, creds: HTTPAuthorizationCredentials | None = Depends(_bearer)
) -> None:
    token = creds.credentials if creds else request.headers.get("X-Access-Token")
    valid = request.app.state.settings.access_token_list
    if not token or not any(hmac.compare_digest(token.encode(), v.encode()) for v in valid):
        raise AppError(401, "UNAUTHORIZED", "Missing or invalid access token")
