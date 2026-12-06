from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request, Response, status

from .auth import require_access_token
from .schemas import DnsRecordCreate, DnsRecordIn, Domain, DomainCreate, TokenInfo, UserInfo
from .service import DomainService

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_access_token)])

UserId = Annotated[
    str,
    Path(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:@-]+$", description="Caller-defined user id"),
]
DomainName = Annotated[str, Path(min_length=1, max_length=253)]
RecordId = Annotated[str, Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9]+$")]


def get_service(request: Request) -> DomainService:
    return request.app.state.service


Svc = Annotated[DomainService, Depends(get_service)]


# ---- users / domains -------------------------------------------------------


@router.get("/users/{user_id}", response_model=UserInfo, tags=["users"])
def get_user(user_id: UserId, svc: Svc):
    """Unknown user ids are treated as new users: empty domain list, no token."""
    return svc.get_user(user_id)


@router.get("/users/{user_id}/domains", response_model=list[Domain], tags=["domains"])
def list_domains(user_id: UserId, svc: Svc):
    return svc.list_domains(user_id)


@router.post("/users/{user_id}/domains", response_model=Domain, status_code=201, tags=["domains"])
async def add_domain(user_id: UserId, body: DomainCreate, svc: Svc, response: Response):
    """Create the zone on Cloudflare, bind it to the user, and extend the user's token to cover it.

    Point the domain's NS records at the returned `name_servers` to activate it.
    Returns 200 if the domain is already bound to this user.
    """
    row, created = await svc.add_domain(user_id, body.domain, body.jump_start)
    if not created:
        response.status_code = status.HTTP_200_OK
    return row


@router.get("/users/{user_id}/domains/{domain}", response_model=Domain, tags=["domains"])
async def get_domain(user_id: UserId, domain: DomainName, svc: Svc, refresh: bool = True):
    """`refresh=true` (default) pulls current status / name servers from Cloudflare."""
    return await svc.get_domain(user_id, domain, refresh)


@router.post("/users/{user_id}/domains/{domain}/activation-check", response_model=Domain, tags=["domains"])
async def activation_check(user_id: UserId, domain: DomainName, svc: Svc):
    return await svc.activation_check(user_id, domain)


@router.delete("/users/{user_id}/domains/{domain}", status_code=204, tags=["domains"])
async def remove_domain(user_id: UserId, domain: DomainName, svc: Svc):
    await svc.remove_domain(user_id, domain)


# ---- DNS records -----------------------------------------------------------


@router.get("/users/{user_id}/domains/{domain}/dns-records", tags=["dns"])
async def list_dns_records(
    user_id: UserId,
    domain: DomainName,
    svc: Svc,
    type: str | None = None,
    name: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    per_page: Annotated[int, Query(ge=5, le=5000)] = 100,
) -> dict[str, Any]:
    params = {k: v for k, v in {"type": type, "name": name, "page": page, "per_page": per_page}.items() if v}
    return await svc.list_dns_records(user_id, domain, params)


@router.post("/users/{user_id}/domains/{domain}/dns-records", status_code=201, tags=["dns"])
async def create_dns_record(user_id: UserId, domain: DomainName, body: DnsRecordCreate, svc: Svc) -> dict[str, Any]:
    return await svc.create_dns_record(user_id, domain, body.payload())


@router.get("/users/{user_id}/domains/{domain}/dns-records/{record_id}", tags=["dns"])
async def get_dns_record(user_id: UserId, domain: DomainName, record_id: RecordId, svc: Svc) -> dict[str, Any]:
    return await svc.get_dns_record(user_id, domain, record_id)


@router.patch("/users/{user_id}/domains/{domain}/dns-records/{record_id}", tags=["dns"])
async def update_dns_record(
    user_id: UserId, domain: DomainName, record_id: RecordId, body: DnsRecordIn, svc: Svc
) -> dict[str, Any]:
    return await svc.update_dns_record(user_id, domain, record_id, body.payload())


@router.delete("/users/{user_id}/domains/{domain}/dns-records/{record_id}", status_code=204, tags=["dns"])
async def delete_dns_record(user_id: UserId, domain: DomainName, record_id: RecordId, svc: Svc):
    await svc.delete_dns_record(user_id, domain, record_id)


# ---- per-user Cloudflare token -------------------------------------------


@router.get("/users/{user_id}/cloudflare-token", response_model=TokenInfo, tags=["token"])
def get_token(user_id: UserId, svc: Svc):
    """The Cloudflare API token that can only operate on this user's zones. 404 if the user has no domains."""
    return svc.get_token(user_id)


@router.post("/users/{user_id}/cloudflare-token/rotate", response_model=TokenInfo, tags=["token"])
async def rotate_token(user_id: UserId, svc: Svc):
    """Roll the token's secret value; the old value stops working immediately."""
    return await svc.rotate_token(user_id)
