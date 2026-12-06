# Kylin Cloudflare Helper API 文档

为第三方平台提供「域名一键接入 Cloudflare」能力的 HTTP API。

- **Base URL**：`http://<host>:<port>`（默认端口 `8000`）
- **版本前缀**：`/api/v1`
- **数据格式**：请求与响应均为 `application/json`（UTF-8）
- **交互式文档**：`/docs`（Swagger UI）、`/redoc`，OpenAPI 定义：`/openapi.json`

---

## 目录

1. [核心概念](#1-核心概念)
2. [鉴权](#2-鉴权)
3. [通用约定](#3-通用约定)
4. [错误处理](#4-错误处理)
5. [接口列表](#5-接口列表)
   - [健康检查](#51-健康检查)
   - [用户](#52-用户)
   - [域名](#53-域名)
   - [DNS 记录](#54-dns-记录)
   - [用户专属 Cloudflare Token](#55-用户专属-cloudflare-token)
6. [典型接入流程](#6-典型接入流程)
7. [数据模型](#7-数据模型)

---

## 1. 核心概念

| 概念 | 说明 |
| --- | --- |
| **调用方** | 接入本服务的平台，持有 Access Token。 |
| **用户（user_id）** | 由调用方定义的用户标识。本服务不需要预先注册用户：数据库中不存在的 `user_id` 视为**新用户**（无域名、无 Token）。 |
| **域名（Zone）** | 所有域名都创建在同一个 Cloudflare 账号下。一个域名只能绑定给一个用户；一个用户可绑定多个域名。 |
| **用户 Token** | 每个用户有且只有一个 Cloudflare API Token，**仅对该用户自己的域名有权限**。绑定第一个域名时自动创建；增删域名时自动调整其资源范围；域名全部删除后 Token 被删除。 |
| **隔离** | 用户只能访问自己的域名。访问他人的域名统一返回 `404 DOMAIN_NOT_FOUND`，不暴露域名归属。 |

---

## 2. 鉴权

除 `/healthz` 外，所有 `/api/v1/*` 接口都必须携带 Access Token，以下两种方式任选其一：

```http
Authorization: Bearer <ACCESS_TOKEN>
```

```http
X-Access-Token: <ACCESS_TOKEN>
```

Access Token 由服务端环境变量 `ACCESS_TOKENS` 配置（多个以逗号分隔）。缺失或错误时返回：

```http
HTTP/1.1 401 Unauthorized

{"error": {"code": "UNAUTHORIZED", "message": "Missing or invalid access token"}}
```

---

## 3. 通用约定

### 3.1 路径参数

| 参数 | 规则 |
| --- | --- |
| `user_id` | 1–128 个字符，仅允许 `A-Z a-z 0-9 _ . : @ -` |
| `domain` | 1–253 个字符。服务端会做规范化：去除首尾空白、转小写、去掉末尾 `.`、国际化域名转为 Punycode（如 `例子.com` → `xn--fsqu00a.com`）。 |
| `record_id` | 1–64 个字符，仅字母和数字（Cloudflare DNS 记录 ID） |

### 3.2 时间格式

`created_at` / `updated_at` 为 UTC 的 ISO 8601 字符串，精确到秒，例如 `2026-12-06T08:30:00+00:00`。

### 3.3 状态码

| 状态码 | 含义 |
| --- | --- |
| `200` | 成功 |
| `201` | 创建成功 |
| `204` | 删除成功，无响应体 |
| `400` | Cloudflare 拒绝了请求参数（如 DNS 记录内容非法） |
| `401` | 未鉴权 |
| `404` | 资源不存在或不属于该用户 |
| `409` | 冲突（域名已被占用等） |
| `422` | 参数校验失败 |
| `500` | 服务端配置错误 |
| `502` | Cloudflare 上游异常或不可达 |

---

## 4. 错误处理

业务错误统一格式：

```json
{
  "error": {
    "code": "DOMAIN_TAKEN",
    "message": "Domain example.com is already bound to another user",
    "details": null
  }
}
```

`details` 为可选字段；Cloudflare 错误时包含其原始错误数组。

| 错误码 | HTTP | 触发场景 |
| --- | --- | --- |
| `UNAUTHORIZED` | 401 | Access Token 缺失或错误 |
| `DOMAIN_NOT_FOUND` | 404 | 域名未绑定，或绑定在其他用户名下 |
| `TOKEN_NOT_FOUND` | 404 | 用户尚未绑定任何域名，因此没有 Cloudflare Token |
| `DOMAIN_TAKEN` | 409 | 域名已被其他用户绑定 |
| `ZONE_EXISTS` | 409 | Cloudflare 账号中已存在该 Zone 但未被任何用户绑定，且服务端未开启 `ALLOW_ADOPT_EXISTING_ZONE` |
| `ZONE_LIMIT_EXCEEDED` | 429 | Cloudflare 账号中未激活（pending）的 Zone 过多（Cloudflare 错误码 1118），需先激活或删除部分待激活域名后重试 |
| `INVALID_DOMAIN` | 422 | 域名格式不合法 |
| `PERMISSION_GROUP_NOT_FOUND` | 500 | 服务端 `CF_TOKEN_PERMISSIONS` 配置了不存在的权限组 |
| `CLOUDFLARE_ERROR` | 400 / 404 / 502 | Cloudflare API 返回错误：其 400 → 400，404 → 404，其它（含网络不可达）→ 502 |

`CLOUDFLARE_ERROR` 示例：

```json
{
  "error": {
    "code": "CLOUDFLARE_ERROR",
    "message": "[9005] Content for A record is invalid.",
    "details": [{"code": 9005, "message": "Content for A record is invalid."}]
  }
}
```

> **注意**：路径参数或请求体字段的**格式校验**（如 `user_id` 含非法字符、缺少必填字段）由 FastAPI 直接处理，
> 返回 `422`，格式为 FastAPI 默认的 `{"detail": [...]}`，而非上面的 `error` 结构。

---

## 5. 接口列表

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/healthz` | 健康检查 |
| GET | `/api/v1/users/{user_id}` | 用户概况 |
| GET | `/api/v1/users/{user_id}/domains` | 域名列表 |
| POST | `/api/v1/users/{user_id}/domains` | 添加域名 |
| GET | `/api/v1/users/{user_id}/domains/{domain}` | 域名详情 |
| POST | `/api/v1/users/{user_id}/domains/{domain}/activation-check` | 触发激活检查 |
| DELETE | `/api/v1/users/{user_id}/domains/{domain}` | 删除域名 |
| GET | `/api/v1/users/{user_id}/domains/{domain}/dns-records` | DNS 记录列表 |
| POST | `/api/v1/users/{user_id}/domains/{domain}/dns-records` | 新建 DNS 记录 |
| GET | `/api/v1/users/{user_id}/domains/{domain}/dns-records/{record_id}` | 获取 DNS 记录 |
| PATCH | `/api/v1/users/{user_id}/domains/{domain}/dns-records/{record_id}` | 修改 DNS 记录 |
| DELETE | `/api/v1/users/{user_id}/domains/{domain}/dns-records/{record_id}` | 删除 DNS 记录 |
| GET | `/api/v1/users/{user_id}/cloudflare-token` | 获取用户 Cloudflare Token |
| POST | `/api/v1/users/{user_id}/cloudflare-token/rotate` | 轮换用户 Cloudflare Token |

下文示例统一使用：

```bash
API=http://127.0.0.1:8000/api/v1
AUTH="Authorization: Bearer $ACCESS_TOKEN"
```

### 5.1 健康检查

#### `GET /healthz`

无需鉴权。

**响应 `200`**

```json
{"status": "ok", "version": "0.1.0"}
```

---

### 5.2 用户

#### `GET /api/v1/users/{user_id}` — 用户概况

不存在的 `user_id` 不会报错，而是返回新用户状态。

**响应 `200`** — [`UserInfo`](#userinfo)

```json
{
  "user_id": "u1001",
  "is_new": false,
  "has_cloudflare_token": true,
  "domains": [
    {
      "domain": "example.com",
      "zone_id": "023e105f4ecef8ad9ca31a8372d0c353",
      "status": "pending",
      "name_servers": ["ada.ns.cloudflare.com", "bob.ns.cloudflare.com"],
      "created_at": "2026-12-06T08:30:00+00:00",
      "updated_at": "2026-12-06T08:30:00+00:00"
    }
  ]
}
```

| 字段 | 说明 |
| --- | --- |
| `is_new` | 用户不存在，或当前没有任何域名时为 `true` |
| `has_cloudflare_token` | 是否已有专属 Cloudflare Token |

```bash
curl "$API/users/u1001" -H "$AUTH"
```

---

### 5.3 域名

#### `GET /api/v1/users/{user_id}/domains` — 域名列表

**响应 `200`** — [`Domain`](#domain) 数组；新用户返回 `[]`。数据来自本地数据库，不实时请求 Cloudflare。

```bash
curl "$API/users/u1001/domains" -H "$AUTH"
```

#### `POST /api/v1/users/{user_id}/domains` — 添加域名

在 Cloudflare 上创建 Zone、绑定给该用户，并把用户 Token 的权限范围扩展到这个 Zone（首次绑定时创建 Token）。

**请求体**

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| `domain` | string | 是 | — | 根域名，如 `example.com` |
| `jump_start` | boolean | 否 | `false` | 让 Cloudflare 自动扫描并导入现有 DNS 记录 |

```json
{"domain": "example.com", "jump_start": false}
```

**响应**

- `201 Created`：新绑定成功，返回 [`Domain`](#domain)
- `200 OK`：该域名已绑定在**当前用户**名下（幂等），返回已有的 [`Domain`](#domain)

```json
{
  "domain": "example.com",
  "zone_id": "023e105f4ecef8ad9ca31a8372d0c353",
  "status": "pending",
  "name_servers": ["ada.ns.cloudflare.com", "bob.ns.cloudflare.com"],
  "created_at": "2026-12-06T08:30:00+00:00",
  "updated_at": "2026-12-06T08:30:00+00:00"
}
```

拿到 `name_servers` 后，需要用户到**域名注册商**处把 NS 修改为这两个地址，Cloudflare 检测到后 `status` 变为 `active`。

**可能的错误**：`422 INVALID_DOMAIN`、`409 DOMAIN_TAKEN`、`409 ZONE_EXISTS`、`429 ZONE_LIMIT_EXCEEDED`、`400/502 CLOUDFLARE_ERROR`。
若创建 Token 失败，服务会回滚（删除新建的 Zone 与绑定关系），可直接重试。

```bash
curl -X POST "$API/users/u1001/domains" -H "$AUTH" \
  -H 'Content-Type: application/json' \
  -d '{"domain":"example.com"}'
```

#### `GET /api/v1/users/{user_id}/domains/{domain}` — 域名详情

**查询参数**

| 参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `refresh` | boolean | `true` | `true` 时从 Cloudflare 拉取最新的 `status`、`name_servers` 并更新本地；`false` 只读本地数据 |

**响应 `200`** — [`Domain`](#domain)

**可能的错误**：`404 DOMAIN_NOT_FOUND`、`CLOUDFLARE_ERROR`

```bash
curl "$API/users/u1001/domains/example.com?refresh=true" -H "$AUTH"
```

#### `POST /api/v1/users/{user_id}/domains/{domain}/activation-check` — 触发激活检查

用户修改 NS 后，可调用此接口让 Cloudflare 立即重新检测（否则需等待 Cloudflare 的周期性检查）。
Cloudflare 对此操作有频率限制，过于频繁会返回 `CLOUDFLARE_ERROR`。

无请求体。**响应 `200`** — 刷新后的 [`Domain`](#domain)

```bash
curl -X POST "$API/users/u1001/domains/example.com/activation-check" -H "$AUTH"
```

#### `DELETE /api/v1/users/{user_id}/domains/{domain}` — 删除域名

解除绑定并收缩用户 Token 的权限范围；如果这是用户的最后一个域名，用户 Token 也会被删除。
服务端 `DELETE_ZONE_ON_REMOVE=true`（默认）时会同时删除 Cloudflare 上的 Zone（**其 DNS 记录一并删除，不可恢复**）；
为 `false` 时仅解绑，Zone 保留在账号中。

**响应 `204 No Content`**

**可能的错误**：`404 DOMAIN_NOT_FOUND`、`CLOUDFLARE_ERROR`

```bash
curl -X DELETE "$API/users/u1001/domains/example.com" -H "$AUTH"
```

---

### 5.4 DNS 记录

DNS 记录接口是对 Cloudflare [DNS Records API](https://developers.cloudflare.com/api/resources/dns/subresources/records/) 的透传封装，
字段含义与 Cloudflare 一致，响应体为 Cloudflare 返回的 `result` 内容。所有接口都会先校验域名归属。

#### `GET .../domains/{domain}/dns-records` — 列表

**查询参数**

| 参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `type` | string | — | 记录类型过滤，如 `A`、`CNAME`、`TXT` |
| `name` | string | — | 完整记录名过滤，如 `www.example.com` |
| `page` | int ≥ 1 | `1` | 页码 |
| `per_page` | int 5–5000 | `100` | 每页条数 |

**响应 `200`**

```json
{
  "result": [
    {
      "id": "372e67954025e0ba6aaa6d586b9e0b59",
      "type": "A",
      "name": "www.example.com",
      "content": "203.0.113.10",
      "proxied": true,
      "ttl": 1,
      "comment": null,
      "created_on": "2026-12-06T08:35:00.000000Z",
      "modified_on": "2026-12-06T08:35:00.000000Z"
    }
  ],
  "result_info": {"page": 1, "per_page": 100, "count": 1, "total_count": 1, "total_pages": 1}
}
```

```bash
curl "$API/users/u1001/domains/example.com/dns-records?type=A" -H "$AUTH"
```

#### `POST .../domains/{domain}/dns-records` — 新建

**请求体**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `type` | string | 是 | `A`、`AAAA`、`CNAME`、`TXT`、`MX`、`NS`、`SRV`、`CAA` 等 |
| `name` | string | 是 | 记录名，可写相对名（`www`）或完整名（`www.example.com`），`@` 表示根域 |
| `content` | string | 视类型 | 记录值；`SRV`、`CAA` 等结构化类型改用 `data` |
| `ttl` | int | 否 | 秒，`1` 表示自动 |
| `proxied` | boolean | 否 | 是否开启 Cloudflare 代理（橙色云朵），仅 `A`/`AAAA`/`CNAME` |
| `priority` | int | 否 | `MX` 等记录的优先级 |
| `comment` | string | 否 | 备注 |
| *其它* | any | 否 | 未列出的字段（如 `data`、`settings`、`tags`）会原样透传给 Cloudflare |

值为 `null` 的字段不会发送给 Cloudflare。

**响应 `201`** — 新建的记录对象（结构同列表中的单条）

```bash
# A 记录（开启代理）
curl -X POST "$API/users/u1001/domains/example.com/dns-records" -H "$AUTH" \
  -H 'Content-Type: application/json' \
  -d '{"type":"A","name":"www","content":"203.0.113.10","proxied":true,"ttl":1}'

# MX 记录
curl -X POST "$API/users/u1001/domains/example.com/dns-records" -H "$AUTH" \
  -H 'Content-Type: application/json' \
  -d '{"type":"MX","name":"@","content":"mx.mail.example.net","priority":10}'

# SRV 记录（使用 data）
curl -X POST "$API/users/u1001/domains/example.com/dns-records" -H "$AUTH" \
  -H 'Content-Type: application/json' \
  -d '{"type":"SRV","name":"_sip._tcp","data":{"priority":10,"weight":5,"port":5060,"target":"sip.example.com"}}'
```

#### `GET .../dns-records/{record_id}` — 获取单条

**响应 `200`** — 记录对象。记录不存在时返回 `404 CLOUDFLARE_ERROR`。

#### `PATCH .../dns-records/{record_id}` — 修改

部分更新：只发送需要修改的字段，字段同「新建」但全部可选。

**响应 `200`** — 修改后的记录对象

```bash
curl -X PATCH "$API/users/u1001/domains/example.com/dns-records/372e67954025e0ba6aaa6d586b9e0b59" \
  -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"content":"203.0.113.20","proxied":false}'
```

#### `DELETE .../dns-records/{record_id}` — 删除

**响应 `204 No Content`**

```bash
curl -X DELETE "$API/users/u1001/domains/example.com/dns-records/372e67954025e0ba6aaa6d586b9e0b59" -H "$AUTH"
```

---

### 5.5 用户专属 Cloudflare Token

用户可使用此 Token 直接调用 Cloudflare API 管理自己的域名。Token 的权限由服务端 `CF_TOKEN_PERMISSIONS`
决定（默认 `Zone Read`、`DNS Read`、`DNS Write`），资源范围仅限该用户当前绑定的 Zone。

> Token 是敏感凭据，调用方应只在用户本人确认后展示，不要写入日志。

#### `GET /api/v1/users/{user_id}/cloudflare-token` — 获取

**响应 `200`** — [`TokenInfo`](#tokeninfo)

```json
{
  "token_id": "ed17574386854bf78a67040be0a770b0",
  "token": "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
  "zones": [
    {"domain": "example.com", "zone_id": "023e105f4ecef8ad9ca31a8372d0c353"}
  ]
}
```

**可能的错误**：`404 TOKEN_NOT_FOUND`（用户还没有绑定任何域名）

```bash
curl "$API/users/u1001/cloudflare-token" -H "$AUTH"
```

#### `POST /api/v1/users/{user_id}/cloudflare-token/rotate` — 轮换

生成新的 Token 值，**旧值立即失效**；`token_id` 和权限范围不变。适用于 Token 泄露等场景。

无请求体。**响应 `200`** — 新的 [`TokenInfo`](#tokeninfo)

**可能的错误**：`404 TOKEN_NOT_FOUND`、`CLOUDFLARE_ERROR`

```bash
curl -X POST "$API/users/u1001/cloudflare-token/rotate" -H "$AUTH"
```

> 增删域名时 Token 只会更新权限范围，**值不会改变**，调用方无需重新获取。

---

## 6. 典型接入流程

```text
1. GET  /users/{uid}                          → 判断 is_new，展示已有域名
2. POST /users/{uid}/domains                  → 得到 name_servers，提示用户去注册商修改 NS
3. POST /users/{uid}/domains/{d}/activation-check
   或  GET /users/{uid}/domains/{d}           → 轮询，直到 status == "active"
4. POST /users/{uid}/domains/{d}/dns-records  → 配置解析
5. GET  /users/{uid}/cloudflare-token         → （可选）给用户自助管理用的 Token
```

`status` 常见取值（来自 Cloudflare）：

| 值 | 说明 |
| --- | --- |
| `initializing` | 刚创建，初始化中 |
| `pending` | 等待用户把 NS 指向 Cloudflare |
| `active` | 已生效 |
| `moved` | NS 已不再指向 Cloudflare |

建议轮询间隔不小于 1 分钟；NS 生效通常需要几分钟到 24 小时，取决于注册商与 TTL。

---

## 7. 数据模型

### Domain

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `domain` | string | 规范化后的域名 |
| `zone_id` | string | Cloudflare Zone ID |
| `status` | string \| null | Zone 状态，见上表 |
| `name_servers` | string[] | Cloudflare 分配的 NS |
| `created_at` | string | 绑定时间（UTC ISO 8601） |
| `updated_at` | string | 本地记录最后更新时间 |

### UserInfo

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `user_id` | string | 用户 ID |
| `is_new` | boolean | 是否为新用户（无域名） |
| `has_cloudflare_token` | boolean | 是否已有 Cloudflare Token |
| `domains` | [Domain](#domain)[] | 已绑定的域名 |

### TokenInfo

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `token_id` | string | Cloudflare Token ID |
| `token` | string | Token 明文值 |
| `zones` | `{domain, zone_id}[]` | Token 当前可访问的 Zone |
