# kylin-cloudflare-helper

给其他平台提供「域名一键接入 Cloudflare」的 HTTP 服务。

- 所有域名（Zone）都放在同一个 Cloudflare 账号下。
- 用户 ID 由调用方决定；数据库里不存在的用户 ID 按**新用户**处理：没有域名、没有 Cloudflare Token。
- 一个用户可以绑定多个域名；每个用户有且只有一个 Cloudflare API Token，该 Token **只对该用户自己的域名有权限**。
  - 绑定第一个域名时创建 Token，之后每次增删域名都会自动更新 Token 的资源范围；域名全部删除后 Token 也会被删除。
- 用户只能读取 / 修改自己的域名，访问他人域名一律返回 404（不泄露归属）。
- 调用方必须携带 Access Token。

技术栈：Python 3.12 · FastAPI · SQLite · uv · Docker

## 一键部署

在服务器上执行：

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/FairylandTech/kylin-cloudflare-helper/main/deploy/deploy.sh)
```

脚本会：检查/安装 Docker（get.docker.com 自带 compose 插件） → 交互式询问 `CF_ACCOUNT_ID`、`CF_API_TOKEN` → 自动生成 Access Token →
写入 `/opt/kylin-cloudflare-helper/.env` 和 `docker-compose.yml` → `docker compose pull && docker compose up -d`
（`restart: unless-stopped`）→ 打印 Access Token。

再次执行即为**升级**（保留配置与数据）。旧版本用 `docker run` 启动的同名容器会被自动替换为 compose 管理。
也可以全部用环境变量预置、无交互运行：

```bash
CF_ACCOUNT_ID=xxx CF_API_TOKEN=yyy PORT=8080 bash <(curl -fsSL https://raw.githubusercontent.com/FairylandTech/kylin-cloudflare-helper/main/deploy/deploy.sh)
```

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `IMAGE` | `ghcr.io/fairylandtech/kylin/kylin-cloudflare-helper:latest` | 镜像（默认从 GHCR 拉取） |
| `INSTALL_DIR` | `/opt/kylin-cloudflare-helper` | 配置（`.env`）与 SQLite 数据目录 |
| `PORT` / `BIND` | `8000` / `0.0.0.0` | 宿主机监听端口 / 地址 |
| `ACCESS_TOKENS` | 随机生成 | 首次安装时可指定 |

`IMAGE`、`PORT`、`BIND` 会写入 `.env`（`IMAGE`、`HOST_PORT`、`HOST_BIND`），之后升级沿用；命令行再次指定则覆盖。
旧版本安装时保存的 Docker Hub 默认镜像 `fairylandtech/kylin-cloudflare-helper:latest` 会在升级时自动切换为 GHCR 镜像。

安装后在安装目录直接用 docker compose 管理：

```bash
cd /opt/kylin-cloudflare-helper
docker compose ps
docker compose logs -f
docker compose pull && docker compose up -d   # 手动升级
docker compose down                           # 停止（数据保留在 data/）
```

### 手动用 docker compose 部署

部署相关文件都在 [deploy/](deploy) 目录：[deploy.sh](deploy/deploy.sh)、[docker-compose.yml](deploy/docker-compose.yml)、
[.env.example](deploy/.env.example)。不使用脚本时，可以直接在该目录下用 docker compose：

```bash
cd deploy
cp .env.example .env   # 填入 ACCESS_TOKENS、CF_ACCOUNT_ID、CF_API_TOKEN；可选 IMAGE、HOST_PORT、HOST_BIND
mkdir -p data && sudo chown 10001:10001 data   # 容器内以 uid 10001 运行，需要可写
docker compose up -d
```

### Cloudflare 主 Token 权限

在 Cloudflare 控制台 → Manage Account → **Account API Tokens** 创建一个账号级 Token，权限至少包括：

- Account · **Account API Tokens: Edit**（用于为每个用户创建/更新/删除子 Token）
- Zone · **Zone: Edit**（创建/删除 Zone）
- Zone · **DNS: Edit**

资源选择 “All zones from an account” → 你的账号。

## 配置项（环境变量）

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `ACCESS_TOKENS` | *(必填)* | 调用方 Access Token，多个用逗号分隔 |
| `CF_ACCOUNT_ID` | *(必填)* | Cloudflare 账号 ID |
| `CF_API_TOKEN` | *(必填)* | 主 Token |
| `CF_TOKEN_PERMISSIONS` | `Zone Read,DNS Read,DNS Write` | 每个用户 Token 获得的 Zone 级权限组（名称或 32 位 ID） |
| `CF_TOKEN_NAME_PREFIX` | `kylin` | 用户 Token 在 Cloudflare 中的名称前缀：`<prefix>-<user_id>` |
| `ALLOW_ADOPT_EXISTING_ZONE` | `false` | Zone 已存在于账号中但未被任何用户绑定时，是否允许直接接管 |
| `DELETE_ZONE_ON_REMOVE` | `true` | 用户删除域名时是否同时删除 Cloudflare Zone（否则仅解绑） |
| `DATABASE_PATH` | `data/kylin.db`（容器内 `/app/data/kylin.db`） | SQLite 路径 |
| `LOG_LEVEL` | `info` | |

> 用户的 Cloudflare Token 明文保存在 SQLite 中，请保护好数据目录（安装脚本会把 `.env` 设为 600）。

## API

所有 `/api/v1/*` 接口需要请求头 `Authorization: Bearer <ACCESS_TOKEN>`（或 `X-Access-Token: <ACCESS_TOKEN>`）。
交互式文档：`http://<host>:<port>/docs`。完整的接口说明、错误码与接入流程见 [docs/API.md](docs/API.md)。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/healthz` | 健康检查（无需鉴权） |
| GET | `/api/v1/users/{user_id}` | 用户概况：`is_new`、是否已有 Token、域名列表 |
| GET | `/api/v1/users/{user_id}/domains` | 域名列表（新用户为 `[]`） |
| POST | `/api/v1/users/{user_id}/domains` | 添加域名 `{"domain": "example.com", "jump_start": false}`；返回 Cloudflare `name_servers` |
| GET | `/api/v1/users/{user_id}/domains/{domain}` | 域名详情，默认从 Cloudflare 刷新状态（`?refresh=false` 只读本地） |
| POST | `/api/v1/users/{user_id}/domains/{domain}/activation-check` | 触发 Cloudflare NS 激活检查 |
| DELETE | `/api/v1/users/{user_id}/domains/{domain}` | 删除域名，并收缩用户 Token 范围 |
| GET | `/api/v1/users/{user_id}/domains/{domain}/dns-records` | DNS 记录列表（`type`、`name`、`page`、`per_page`） |
| POST | `/api/v1/users/{user_id}/domains/{domain}/dns-records` | 新建 DNS 记录（字段同 Cloudflare API） |
| GET / PATCH / DELETE | `/api/v1/users/{user_id}/domains/{domain}/dns-records/{record_id}` | 读取 / 修改 / 删除 DNS 记录 |
| GET | `/api/v1/users/{user_id}/cloudflare-token` | 获取该用户专属 Cloudflare Token（无域名时 404） |
| POST | `/api/v1/users/{user_id}/cloudflare-token/rotate` | 轮换 Token 值，旧值立即失效 |

`user_id` 允许字符：`A-Z a-z 0-9 _ . : @ -`，最长 128。

错误响应格式：

```json
{"error": {"code": "DOMAIN_TAKEN", "message": "Domain example.com is already bound to another user"}}
```

常见错误码：`UNAUTHORIZED`(401)、`DOMAIN_NOT_FOUND`(404)、`TOKEN_NOT_FOUND`(404)、`DOMAIN_TAKEN`(409)、
`ZONE_EXISTS`(409)、`ZONE_LIMIT_EXCEEDED`(429)、`INVALID_DOMAIN`(422)、`CLOUDFLARE_ERROR`(400/404/502)。

### 示例

```bash
API=http://127.0.0.1:8000/api/v1
AUTH="Authorization: Bearer $ACCESS_TOKEN"

# 新用户添加域名
curl -X POST "$API/users/u1001/domains" -H "$AUTH" -H 'Content-Type: application/json' -d '{"domain":"example.com"}'

# 添加 DNS 记录
curl -X POST "$API/users/u1001/domains/example.com/dns-records" -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"type":"A","name":"www","content":"203.0.113.10","proxied":true}'

# 取得该用户专属的 Cloudflare Token
curl "$API/users/u1001/cloudflare-token" -H "$AUTH"
```

## 本地开发

```bash
uv sync
cp deploy/.env.example .env   # 填入配置（本地运行读取仓库根目录的 .env）
uv run kylin-cloudflare-helper
uv run pytest
```

## 发布镜像（Docker Hub + GHCR）

`.github/workflows/docker-publish.yml` 会在 push 到 `main` 或打 `v*` tag 时先跑测试，再构建
`linux/amd64` + `linux/arm64` 镜像，**同时**推送到两个仓库。镜像标签只有两种：

- push 到 `main`：只发布 `latest`
- 打 tag：只发布与 tag 同名的标签，例如 tag `v0.2.0` → `fairylandfuture/kylin-cloudflare-helper:v0.2.0`。
  tag 必须是 `vX.Y.Z` 格式，且与 `pyproject.toml` 的 `version` 一致，否则发布失败

发布新版本：改 `pyproject.toml` 的 `version` → `uv lock` → 提交并合并到 `main` → `git tag v0.2.0 && git push origin v0.2.0`。

| 仓库 | 默认镜像名 |
| --- | --- |
| Docker Hub | `<DOCKERHUB_USERNAME>/kylin-cloudflare-helper`（Docker Hub 只允许两段路径） |
| GHCR | `ghcr.io/<仓库所有者小写>/kylin/kylin-cloudflare-helper`，即 `ghcr.io/fairylandtech/kylin/kylin-cloudflare-helper` |

在 GitHub 仓库 Settings → Secrets and variables → Actions 中配置：

- Secrets：`DOCKERHUB_USERNAME`、`DOCKERHUB_TOKEN`（Docker Hub Access Token）
- Variables（可选）：`DOCKERHUB_IMAGE`、`GHCR_IMAGE`，用于覆盖上面的默认镜像名

GHCR 不需要额外的 Secret：workflow 已声明 `packages: write`，用内置的 `GITHUB_TOKEN` 登录推送。

**GHCR 首次推送后要做的事**：新建的 package 默认是**私有**的，匿名 `docker pull` 会失败。到
GitHub → 组织（或个人）主页 → Packages → `kylin/kylin-cloudflare-helper` → Package settings →
Change visibility 设为 **Public**。如果组织禁止公开 package，需要先在组织 Settings → Packages 中允许。
镜像的 `org.opencontainers.image.source` 标签会让 package 自动关联到本仓库。

部署默认使用 GHCR 镜像（`deploy/deploy.sh`、`deploy/docker-compose.yml` 的 `IMAGE` 默认值）。改从 Docker Hub 部署：

```bash
IMAGE=fairylandfuture/kylin-cloudflare-helper:latest bash <(curl -fsSL https://raw.githubusercontent.com/FairylandTech/kylin-cloudflare-helper/main/deploy/deploy.sh)
```

如果 GHCR 镜像名不是 `ghcr.io/fairylandtech/kylin/kylin-cloudflare-helper`，请同步修改 `deploy/deploy.sh` 中的 `DEFAULT_IMAGE`
以及两份 compose 中的 `IMAGE` 默认值。

手动发布：

```bash
echo "$GITHUB_PAT" | docker login ghcr.io -u <github-user> --password-stdin   # PAT 需要 write:packages
docker buildx build --platform linux/amd64,linux/arm64 \
  -t <user>/kylin-cloudflare-helper:latest \
  -t ghcr.io/fairylandtech/kylin/kylin-cloudflare-helper:latest \
  --push .
```
