from typing import Any

import httpx

from .errors import CloudflareError

# Cloudflare error code returned when creating a zone that already exists.
ZONE_ALREADY_EXISTS = 1061
# Account has too many zones that are not yet active (pending); new zones are refused until some are activated.
ZONE_LIMIT_EXCEEDED = 1118


class CloudflareClient:
    """Minimal async client for the Cloudflare v4 API, scoped to one account."""

    def __init__(self, api_token: str, account_id: str, base_url: str, timeout: float = 30.0):
        self.account_id = account_id
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_token}"},
            timeout=timeout,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(self, method: str, path: str, *, envelope: bool = False, **kwargs: Any) -> Any:
        try:
            resp = await self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise CloudflareError(502, message=f"Cloudflare unreachable: {exc}") from exc
        try:
            body = resp.json()
        except ValueError:
            raise CloudflareError(resp.status_code, message=f"Non-JSON response (HTTP {resp.status_code})")
        if not resp.is_success or not body.get("success", False):
            raise CloudflareError(resp.status_code, body.get("errors") or [])
        return body if envelope else body.get("result")

    # ---- zones -------------------------------------------------------------

    async def create_zone(self, name: str, jump_start: bool = False) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/zones",
            json={"name": name, "account": {"id": self.account_id}, "type": "full", "jump_start": jump_start},
        )

    async def find_zone(self, name: str) -> dict[str, Any] | None:
        result = await self._request("GET", "/zones", params={"name": name, "account.id": self.account_id})
        return result[0] if result else None

    async def get_zone(self, zone_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/zones/{zone_id}")

    async def delete_zone(self, zone_id: str) -> None:
        await self._request("DELETE", f"/zones/{zone_id}")

    async def activation_check(self, zone_id: str) -> dict[str, Any]:
        return await self._request("PUT", f"/zones/{zone_id}/activation_check")

    # ---- DNS records -------------------------------------------------------

    async def list_dns_records(self, zone_id: str, params: dict[str, Any]) -> dict[str, Any]:
        return await self._request("GET", f"/zones/{zone_id}/dns_records", params=params, envelope=True)

    async def get_dns_record(self, zone_id: str, record_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/zones/{zone_id}/dns_records/{record_id}")

    async def create_dns_record(self, zone_id: str, record: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", f"/zones/{zone_id}/dns_records", json=record)

    async def update_dns_record(self, zone_id: str, record_id: str, record: dict[str, Any]) -> dict[str, Any]:
        return await self._request("PATCH", f"/zones/{zone_id}/dns_records/{record_id}", json=record)

    async def delete_dns_record(self, zone_id: str, record_id: str) -> None:
        await self._request("DELETE", f"/zones/{zone_id}/dns_records/{record_id}")

    # ---- account-owned API tokens -----------------------------------------

    async def list_permission_groups(self) -> list[dict[str, Any]]:
        return await self._request("GET", f"/accounts/{self.account_id}/tokens/permission_groups")

    async def create_token(self, name: str, policies: list[dict[str, Any]]) -> dict[str, Any]:
        return await self._request(
            "POST", f"/accounts/{self.account_id}/tokens", json={"name": name, "policies": policies}
        )

    async def update_token(self, token_id: str, name: str, policies: list[dict[str, Any]]) -> dict[str, Any]:
        return await self._request(
            "PUT",
            f"/accounts/{self.account_id}/tokens/{token_id}",
            json={"name": name, "policies": policies, "status": "active"},
        )

    async def delete_token(self, token_id: str) -> None:
        await self._request("DELETE", f"/accounts/{self.account_id}/tokens/{token_id}")

    async def roll_token(self, token_id: str) -> str:
        return await self._request("PUT", f"/accounts/{self.account_id}/tokens/{token_id}/value", json={})

    async def verify_master_token(self) -> dict[str, Any]:
        return await self._request("GET", f"/accounts/{self.account_id}/tokens/verify")
