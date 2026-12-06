from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class DomainCreate(BaseModel):
    domain: str = Field(..., examples=["example.com"])
    jump_start: bool = Field(False, description="Let Cloudflare scan and import existing DNS records")


class Domain(BaseModel):
    domain: str
    zone_id: str
    status: str | None
    name_servers: list[str]
    created_at: str
    updated_at: str


class UserInfo(BaseModel):
    user_id: str
    is_new: bool
    has_cloudflare_token: bool
    domains: list[Domain]


class TokenInfo(BaseModel):
    token_id: str
    token: str
    zones: list[dict[str, str]]


class DnsRecordIn(BaseModel):
    """Body forwarded to Cloudflare. Unknown fields (e.g. data, settings, tags) are passed through."""

    model_config = ConfigDict(extra="allow")

    type: str | None = Field(None, examples=["A"])
    name: str | None = Field(None, examples=["www"])
    content: str | None = Field(None, examples=["203.0.113.10"])
    ttl: int | None = Field(None, description="1 = automatic")
    proxied: bool | None = None
    priority: int | None = None
    comment: str | None = None

    def payload(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


class DnsRecordCreate(DnsRecordIn):
    type: str = Field(..., examples=["A"])
    name: str = Field(..., examples=["www"])
    content: str | None = Field(None, examples=["203.0.113.10"])
