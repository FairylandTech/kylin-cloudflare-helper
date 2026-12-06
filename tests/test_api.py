import itertools
import uuid

import pytest
from fastapi.testclient import TestClient

from kylin_cloudflare_helper.config import Settings
from kylin_cloudflare_helper.errors import CloudflareError
from kylin_cloudflare_helper.main import create_app

TOKEN = "test-access-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
PERM_GROUPS = [
    {"id": "a" * 32, "name": "Zone Read", "scopes": ["com.cloudflare.api.account.zone"]},
    {"id": "b" * 32, "name": "DNS Read", "scopes": ["com.cloudflare.api.account.zone"]},
    {"id": "c" * 32, "name": "DNS Write", "scopes": ["com.cloudflare.api.account.zone"]},
    {"id": "d" * 32, "name": "DNS Write", "scopes": ["com.cloudflare.api.account"]},
]


class FakeCloudflare:
    """In-memory stand-in for CloudflareClient."""

    account_id = "acc"

    def __init__(self):
        self.zones: dict[str, dict] = {}
        self.tokens: dict[str, dict] = {}
        self.records: dict[str, dict[str, dict]] = {}
        self.fail_token_create = False
        self.zone_limit_exceeded = False
        self._n = itertools.count(1)

    def _id(self) -> str:
        return uuid.uuid4().hex

    async def create_zone(self, name, jump_start=False):
        if self.zone_limit_exceeded:
            raise CloudflareError(400, [{"code": 1118, "message": "You have exceeded the limit for adding zones."}])
        if any(z["name"] == name for z in self.zones.values()):
            raise CloudflareError(400, [{"code": 1061, "message": "already exists"}])
        zid = self._id()
        self.zones[zid] = {"id": zid, "name": name, "status": "pending", "name_servers": ["a.ns.cf", "b.ns.cf"]}
        self.records[zid] = {}
        return self.zones[zid]

    async def find_zone(self, name):
        return next((z for z in self.zones.values() if z["name"] == name), None)

    async def get_zone(self, zone_id):
        if zone_id not in self.zones:
            raise CloudflareError(404, [{"code": 1001, "message": "not found"}])
        return self.zones[zone_id]

    async def delete_zone(self, zone_id):
        if self.zones.pop(zone_id, None) is None:
            raise CloudflareError(404, [{"code": 1001, "message": "not found"}])

    async def activation_check(self, zone_id):
        self.zones[zone_id]["status"] = "active"
        return {"id": zone_id}

    async def list_dns_records(self, zone_id, params):
        return {"result": list(self.records[zone_id].values()), "result_info": {"page": 1}}

    async def get_dns_record(self, zone_id, record_id):
        if record_id not in self.records[zone_id]:
            raise CloudflareError(404, [{"code": 81044, "message": "Record does not exist."}])
        return self.records[zone_id][record_id]

    async def create_dns_record(self, zone_id, record):
        rid = self._id()
        self.records[zone_id][rid] = {"id": rid, **record}
        return self.records[zone_id][rid]

    async def update_dns_record(self, zone_id, record_id, record):
        rec = await self.get_dns_record(zone_id, record_id)
        rec.update(record)
        return rec

    async def delete_dns_record(self, zone_id, record_id):
        await self.get_dns_record(zone_id, record_id)
        del self.records[zone_id][record_id]

    async def list_permission_groups(self):
        return PERM_GROUPS

    async def create_token(self, name, policies):
        if self.fail_token_create:
            raise CloudflareError(403, [{"code": 9109, "message": "Unauthorized"}])
        tid = self._id()
        self.tokens[tid] = {"id": tid, "name": name, "policies": policies, "value": f"value-{next(self._n)}"}
        return self.tokens[tid]

    async def update_token(self, token_id, name, policies):
        if token_id not in self.tokens:
            raise CloudflareError(404, [{"code": 1000, "message": "not found"}])
        self.tokens[token_id].update(name=name, policies=policies)
        return self.tokens[token_id]

    async def delete_token(self, token_id):
        if self.tokens.pop(token_id, None) is None:
            raise CloudflareError(404, [{"code": 1000, "message": "not found"}])

    async def roll_token(self, token_id):
        self.tokens[token_id]["value"] = f"value-{next(self._n)}"
        return self.tokens[token_id]["value"]

    def token_zone_ids(self, token_id) -> set[str]:
        res = self.tokens[token_id]["policies"][0]["resources"]
        return {k.rsplit(".", 1)[1] for k in res}


@pytest.fixture
def cf():
    return FakeCloudflare()


@pytest.fixture
def client(cf, tmp_path):
    settings = Settings(_env_file=None, access_tokens=TOKEN, database_path=str(tmp_path / "t.db"))
    with TestClient(create_app(settings, cf_client=cf)) as c:
        yield c


def test_requires_access_token(client):
    assert client.get("/api/v1/users/u1").status_code == 401
    assert client.get("/api/v1/users/u1", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/v1/users/u1", headers={"X-Access-Token": TOKEN}).status_code == 200
    assert client.get("/healthz").status_code == 200


def test_unknown_user_is_new(client):
    r = client.get("/api/v1/users/brand-new", headers=AUTH)
    assert r.json() == {"user_id": "brand-new", "is_new": True, "has_cloudflare_token": False, "domains": []}
    assert client.get("/api/v1/users/brand-new/domains", headers=AUTH).json() == []
    assert client.get("/api/v1/users/brand-new/cloudflare-token", headers=AUTH).status_code == 404


def test_add_domains_scopes_token_to_user_zones(client, cf):
    r = client.post("/api/v1/users/u1/domains", json={"domain": "Example.COM."}, headers=AUTH)
    assert r.status_code == 201, r.text
    d1 = r.json()
    assert d1["domain"] == "example.com"
    assert d1["name_servers"] == ["a.ns.cf", "b.ns.cf"]

    tok = client.get("/api/v1/users/u1/cloudflare-token", headers=AUTH).json()
    assert cf.token_zone_ids(tok["token_id"]) == {d1["zone_id"]}
    perm_ids = {p["id"] for p in cf.tokens[tok["token_id"]]["policies"][0]["permission_groups"]}
    assert perm_ids == {"a" * 32, "b" * 32, "c" * 32}  # only zone-scoped groups

    d2 = client.post("/api/v1/users/u1/domains", json={"domain": "example.org"}, headers=AUTH).json()
    tok2 = client.get("/api/v1/users/u1/cloudflare-token", headers=AUTH).json()
    assert tok2["token_id"] == tok["token_id"]  # same token, widened
    assert cf.token_zone_ids(tok["token_id"]) == {d1["zone_id"], d2["zone_id"]}

    # Re-adding own domain is idempotent
    assert client.post("/api/v1/users/u1/domains", json={"domain": "example.com"}, headers=AUTH).status_code == 200

    user = client.get("/api/v1/users/u1", headers=AUTH).json()
    assert user["is_new"] is False and user["has_cloudflare_token"] is True
    assert [d["domain"] for d in user["domains"]] == ["example.com", "example.org"]


def test_users_are_isolated(client, cf):
    client.post("/api/v1/users/alice/domains", json={"domain": "alice.com"}, headers=AUTH)
    client.post("/api/v1/users/bob/domains", json={"domain": "bob.com"}, headers=AUTH)

    # Bob cannot claim, read, modify or delete Alice's domain
    r = client.post("/api/v1/users/bob/domains", json={"domain": "alice.com"}, headers=AUTH)
    assert r.status_code == 409 and r.json()["error"]["code"] == "DOMAIN_TAKEN"
    assert client.get("/api/v1/users/bob/domains/alice.com", headers=AUTH).status_code == 404
    assert client.get("/api/v1/users/bob/domains/alice.com/dns-records", headers=AUTH).status_code == 404
    assert (
        client.post(
            "/api/v1/users/bob/domains/alice.com/dns-records",
            json={"type": "A", "name": "x", "content": "1.1.1.1"},
            headers=AUTH,
        ).status_code
        == 404
    )
    assert client.delete("/api/v1/users/bob/domains/alice.com", headers=AUTH).status_code == 404
    assert [d["domain"] for d in client.get("/api/v1/users/bob/domains", headers=AUTH).json()] == ["bob.com"]

    a = client.get("/api/v1/users/alice/cloudflare-token", headers=AUTH).json()
    b = client.get("/api/v1/users/bob/cloudflare-token", headers=AUTH).json()
    assert a["token_id"] != b["token_id"]
    assert cf.token_zone_ids(a["token_id"]).isdisjoint(cf.token_zone_ids(b["token_id"]))


def test_dns_record_crud(client):
    client.post("/api/v1/users/u1/domains", json={"domain": "dns.com"}, headers=AUTH)
    base = "/api/v1/users/u1/domains/dns.com/dns-records"
    rec = client.post(base, json={"type": "A", "name": "www", "content": "1.2.3.4", "proxied": True}, headers=AUTH)
    assert rec.status_code == 201
    rid = rec.json()["id"]
    upd = client.patch(f"{base}/{rid}", json={"content": "5.6.7.8"}, headers=AUTH).json()
    assert upd["content"] == "5.6.7.8" and upd["proxied"] is True
    assert len(client.get(base, headers=AUTH).json()["result"]) == 1
    assert client.delete(f"{base}/{rid}", headers=AUTH).status_code == 204
    assert client.get(f"{base}/{rid}", headers=AUTH).status_code == 404


def test_remove_domains_shrinks_then_deletes_token(client, cf):
    d1 = client.post("/api/v1/users/u1/domains", json={"domain": "one.com"}, headers=AUTH).json()
    d2 = client.post("/api/v1/users/u1/domains", json={"domain": "two.com"}, headers=AUTH).json()
    tid = client.get("/api/v1/users/u1/cloudflare-token", headers=AUTH).json()["token_id"]

    assert client.delete("/api/v1/users/u1/domains/one.com", headers=AUTH).status_code == 204
    assert d1["zone_id"] not in cf.zones
    assert cf.token_zone_ids(tid) == {d2["zone_id"]}

    assert client.delete("/api/v1/users/u1/domains/two.com", headers=AUTH).status_code == 204
    assert tid not in cf.tokens
    assert client.get("/api/v1/users/u1/cloudflare-token", headers=AUTH).status_code == 404
    assert client.get("/api/v1/users/u1", headers=AUTH).json()["is_new"] is True


def test_token_failure_rolls_back_zone(client, cf):
    cf.fail_token_create = True
    r = client.post("/api/v1/users/u1/domains", json={"domain": "rollback.com"}, headers=AUTH)
    assert r.status_code == 502
    assert cf.zones == {}
    assert client.get("/api/v1/users/u1/domains", headers=AUTH).json() == []


def test_existing_unbound_zone_is_rejected(client, cf):
    import asyncio

    asyncio.run(cf.create_zone("manual.com"))
    r = client.post("/api/v1/users/u1/domains", json={"domain": "manual.com"}, headers=AUTH)
    assert r.status_code == 409 and r.json()["error"]["code"] == "ZONE_EXISTS"


def test_zone_limit_exceeded(client, cf):
    client.post("/api/v1/users/u1/domains", json={"domain": "first.com"}, headers=AUTH)
    cf.zone_limit_exceeded = True
    r = client.post("/api/v1/users/u1/domains", json={"domain": "second.com"}, headers=AUTH)
    assert r.status_code == 429
    err = r.json()["error"]
    assert err["code"] == "ZONE_LIMIT_EXCEEDED" and err["details"][0]["code"] == 1118
    assert [d["domain"] for d in client.get("/api/v1/users/u1/domains", headers=AUTH).json()] == ["first.com"]
    (token_id,) = cf.tokens
    assert len(cf.token_zone_ids(token_id)) == 1


def test_rotate_and_status_refresh(client, cf):
    client.post("/api/v1/users/u1/domains", json={"domain": "rot.com"}, headers=AUTH)
    old = client.get("/api/v1/users/u1/cloudflare-token", headers=AUTH).json()["token"]
    new = client.post("/api/v1/users/u1/cloudflare-token/rotate", headers=AUTH).json()["token"]
    assert new != old
    r = client.post("/api/v1/users/u1/domains/rot.com/activation-check", headers=AUTH)
    assert r.json()["status"] == "active"


@pytest.mark.parametrize("bad", ["not a domain", "-x.com", "com", "a..com", "x" * 300 + ".com"])
def test_invalid_domain(client, bad):
    r = client.post("/api/v1/users/u1/domains", json={"domain": bad}, headers=AUTH)
    assert r.status_code == 422


def test_invalid_user_id(client):
    assert client.get("/api/v1/users/bad%20id", headers=AUTH).status_code == 422
