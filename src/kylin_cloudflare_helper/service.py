import asyncio
import logging
import re
import sqlite3
from collections import defaultdict
from typing import Any

from .cloudflare import ZONE_ALREADY_EXISTS, ZONE_LIMIT_EXCEEDED, CloudflareClient
from .config import Settings
from .db import Database
from .errors import AppError, CloudflareError

log = logging.getLogger(__name__)

ZONE_SCOPE = "com.cloudflare.api.account.zone"
_PERMISSION_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$"
)


def normalize_domain(raw: str) -> str:
    name = raw.strip().lower().rstrip(".")
    try:
        name = name.encode("idna").decode("ascii")
    except UnicodeError:
        raise AppError(422, "INVALID_DOMAIN", f"Invalid domain: {raw!r}")
    if not _DOMAIN_RE.match(name):
        raise AppError(422, "INVALID_DOMAIN", f"Invalid domain: {raw!r}")
    return name


def _zone_summary(zone: dict[str, Any]) -> tuple[str | None, list[str]]:
    return zone.get("status"), list(zone.get("name_servers") or [])


class DomainService:
    """Business logic. Every user-facing method is scoped to one user id."""

    def __init__(self, db: Database, cf: CloudflareClient, settings: Settings):
        self.db = db
        self.cf = cf
        self.settings = settings
        self._user_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._permission_ids: list[str] | None = None

    # ---- helpers -----------------------------------------------------------

    def _owned(self, user_id: str, domain: str) -> dict[str, Any]:
        """Return the domain row if it belongs to user_id; 404 otherwise (never reveal other owners)."""
        name = normalize_domain(domain)
        row = self.db.get_domain(name)
        if not row or row["user_id"] != user_id:
            raise AppError(404, "DOMAIN_NOT_FOUND", f"Domain {name} is not bound to this user")
        return row

    async def _resolve_permission_ids(self) -> list[str]:
        if self._permission_ids is not None:
            return self._permission_ids
        wanted = self.settings.token_permission_list
        ids = [w for w in wanted if _PERMISSION_ID_RE.match(w)]
        names = [w for w in wanted if not _PERMISSION_ID_RE.match(w)]
        if names:
            groups = await self.cf.list_permission_groups()
            by_name = {g["name"]: g["id"] for g in groups if ZONE_SCOPE in (g.get("scopes") or [])}
            missing = [n for n in names if n not in by_name]
            if missing:
                raise AppError(
                    500, "PERMISSION_GROUP_NOT_FOUND", f"Unknown zone permission group(s): {', '.join(missing)}"
                )
            ids += [by_name[n] for n in names]
        self._permission_ids = ids
        return ids

    async def _policies(self, zone_ids: list[str]) -> list[dict[str, Any]]:
        perm_ids = await self._resolve_permission_ids()
        return [
            {
                "effect": "allow",
                "resources": {f"{ZONE_SCOPE}.{zid}": "*" for zid in zone_ids},
                "permission_groups": [{"id": pid} for pid in perm_ids],
            }
        ]

    def _token_name(self, user_id: str) -> str:
        return f"{self.settings.cf_token_name_prefix}-{user_id}"

    async def _sync_token(self, user_id: str) -> None:
        """Make the user's Cloudflare token cover exactly the user's zones (or not exist if there are none)."""
        user = self.db.get_user(user_id)
        if not user:
            return
        zone_ids = [d["zone_id"] for d in self.db.list_domains(user_id)]
        token_id = user["cf_token_id"]

        if not zone_ids:
            if token_id:
                try:
                    await self.cf.delete_token(token_id)
                except CloudflareError as exc:
                    if exc.status_code != 404:
                        raise
                self.db.set_user_token(user_id, None, None)
            return

        policies = await self._policies(zone_ids)
        if token_id:
            try:
                await self.cf.update_token(token_id, self._token_name(user_id), policies)
                return
            except CloudflareError as exc:
                if exc.status_code != 404:
                    raise
                log.warning("token %s for user %s vanished on Cloudflare; recreating", token_id, user_id)
        created = await self.cf.create_token(self._token_name(user_id), policies)
        self.db.set_user_token(user_id, created["id"], created["value"])

    # ---- users -------------------------------------------------------------

    def get_user(self, user_id: str) -> dict[str, Any]:
        user = self.db.get_user(user_id)
        domains = self.db.list_domains(user_id) if user else []
        return {
            "user_id": user_id,
            "is_new": user is None or not domains,
            "has_cloudflare_token": bool(user and user["cf_token_id"]),
            "domains": domains,
        }

    def list_domains(self, user_id: str) -> list[dict[str, Any]]:
        return self.db.list_domains(user_id)

    # ---- domains -----------------------------------------------------------

    async def add_domain(self, user_id: str, raw_domain: str, jump_start: bool = False) -> tuple[dict[str, Any], bool]:
        """Bind a domain to the user. Returns (domain row, created)."""
        name = normalize_domain(raw_domain)
        async with self._user_locks[user_id]:
            existing = self.db.get_domain(name)
            if existing:
                if existing["user_id"] == user_id:
                    return existing, False
                raise AppError(409, "DOMAIN_TAKEN", f"Domain {name} is already bound to another user")

            created_zone = True
            try:
                zone = await self.cf.create_zone(name, jump_start=jump_start)
            except CloudflareError as exc:
                if ZONE_LIMIT_EXCEEDED in exc.codes:
                    raise AppError(
                        429,
                        "ZONE_LIMIT_EXCEEDED",
                        "The Cloudflare account has too many pending (not yet activated) zones; "
                        "activate or remove some pending domains, then try again",
                        details=exc.errors,
                    ) from exc
                if ZONE_ALREADY_EXISTS not in exc.codes:
                    raise
                zone = await self.cf.find_zone(name) if self.settings.allow_adopt_existing_zone else None
                if not zone:
                    raise AppError(409, "ZONE_EXISTS", f"Zone {name} already exists on Cloudflare") from exc
                created_zone = False

            status, name_servers = _zone_summary(zone)
            self.db.ensure_user(user_id)
            try:
                self.db.add_domain(user_id, name, zone["id"], status, name_servers)
            except sqlite3.IntegrityError as exc:
                if created_zone:
                    await self._safe_delete_zone(zone["id"])
                raise AppError(409, "DOMAIN_TAKEN", f"Domain {name} is already bound") from exc

            try:
                await self._sync_token(user_id)
            except Exception:
                log.exception("token sync failed for %s; rolling back %s", user_id, name)
                self.db.delete_domain(name)
                if created_zone:
                    await self._safe_delete_zone(zone["id"])
                raise
            return self.db.get_domain(name), True

    async def _safe_delete_zone(self, zone_id: str) -> None:
        try:
            await self.cf.delete_zone(zone_id)
        except CloudflareError:
            log.exception("failed to delete zone %s during rollback", zone_id)

    async def get_domain(self, user_id: str, domain: str, refresh: bool = True) -> dict[str, Any]:
        row = self._owned(user_id, domain)
        if refresh:
            zone = await self.cf.get_zone(row["zone_id"])
            status, ns = _zone_summary(zone)
            self.db.update_domain(row["domain"], status, ns)
            row = self.db.get_domain(row["domain"])
        return row

    async def activation_check(self, user_id: str, domain: str) -> dict[str, Any]:
        row = self._owned(user_id, domain)
        await self.cf.activation_check(row["zone_id"])
        return await self.get_domain(user_id, row["domain"], refresh=True)

    async def remove_domain(self, user_id: str, domain: str) -> None:
        async with self._user_locks[user_id]:
            row = self._owned(user_id, domain)
            if self.settings.delete_zone_on_remove:
                try:
                    await self.cf.delete_zone(row["zone_id"])
                except CloudflareError as exc:
                    if exc.status_code != 404:
                        raise
            self.db.delete_domain(row["domain"])
            await self._sync_token(user_id)

    # ---- DNS records -------------------------------------------------------

    async def list_dns_records(self, user_id: str, domain: str, params: dict[str, Any]) -> dict[str, Any]:
        row = self._owned(user_id, domain)
        body = await self.cf.list_dns_records(row["zone_id"], params)
        return {"result": body.get("result", []), "result_info": body.get("result_info")}

    async def get_dns_record(self, user_id: str, domain: str, record_id: str) -> dict[str, Any]:
        row = self._owned(user_id, domain)
        return await self.cf.get_dns_record(row["zone_id"], record_id)

    async def create_dns_record(self, user_id: str, domain: str, record: dict[str, Any]) -> dict[str, Any]:
        row = self._owned(user_id, domain)
        return await self.cf.create_dns_record(row["zone_id"], record)

    async def update_dns_record(self, user_id: str, domain: str, record_id: str, record: dict[str, Any]) -> dict[str, Any]:
        row = self._owned(user_id, domain)
        return await self.cf.update_dns_record(row["zone_id"], record_id, record)

    async def delete_dns_record(self, user_id: str, domain: str, record_id: str) -> None:
        row = self._owned(user_id, domain)
        await self.cf.delete_dns_record(row["zone_id"], record_id)

    # ---- per-user Cloudflare token ----------------------------------------

    def get_token(self, user_id: str) -> dict[str, Any]:
        user = self.db.get_user(user_id)
        if not user or not user["cf_token_id"]:
            raise AppError(404, "TOKEN_NOT_FOUND", "User has no Cloudflare token (no domains bound yet)")
        return {
            "token_id": user["cf_token_id"],
            "token": user["cf_token_value"],
            "zones": [{"domain": d["domain"], "zone_id": d["zone_id"]} for d in self.db.list_domains(user_id)],
        }

    async def rotate_token(self, user_id: str) -> dict[str, Any]:
        async with self._user_locks[user_id]:
            user = self.db.get_user(user_id)
            if not user or not user["cf_token_id"]:
                raise AppError(404, "TOKEN_NOT_FOUND", "User has no Cloudflare token (no domains bound yet)")
            value = await self.cf.roll_token(user["cf_token_id"])
            self.db.set_user_token(user_id, user["cf_token_id"], value)
        return self.get_token(user_id)
