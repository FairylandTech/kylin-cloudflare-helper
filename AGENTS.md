# AGENTS.md

给在本仓库工作的 AI 编程助手（及新加入的开发者）的说明。项目背景、部署与配置项见 [README.md](README.md)，
对外接口说明见 [docs/API.md](docs/API.md)。

## 项目概览

`kylin-cloudflare-helper` 是一个 FastAPI 服务，供其他平台调用，把用户的域名接入同一个 Cloudflare 账号，
并为每个用户维护一个**只对其自己域名有权限**的 Cloudflare API Token。

技术栈：Python 3.12 · FastAPI · httpx · pydantic-settings · SQLite（标准库 `sqlite3`）· uv · Docker / docker compose

## 常用命令

```bash
uv sync                          # 安装依赖（含 dev 组）
uv run pytest -q                 # 运行测试（CI 同样执行这条）
uv run kylin-cloudflare-helper   # 本地启动，读取当前目录 .env；文档在 http://127.0.0.1:8000/docs
uv add <pkg>                     # 添加依赖，会同时更新 uv.lock
```

- 依赖只通过 `uv` 管理，**必须提交 `uv.lock`**；CI 和 Dockerfile 都用 `--frozen`，锁文件不同步会直接失败。
- 项目未配置 linter / formatter；保持现有风格：类型标注、行宽约 120、双引号。

## 目录结构

```text
src/kylin_cloudflare_helper/
  __init__.py     # __version__、命令行入口 main()
  main.py         # create_app()：生命周期、异常处理器、/healthz
  api.py          # 路由（/api/v1），路径参数校验；不放业务逻辑
  service.py      # DomainService：全部业务逻辑、用户 Token 同步、回滚
  cloudflare.py   # CloudflareClient：Cloudflare v4 API 的薄封装
  db.py           # Database：SQLite 读写（users / domains 两张表）
  schemas.py      # Pydantic 请求 / 响应模型
  errors.py       # AppError（业务错误）、CloudflareError（上游错误）
  auth.py         # Access Token 校验
  config.py       # Settings（环境变量 / .env）
tests/test_api.py # 通过 FakeCloudflare 做的端到端 API 测试
docs/API.md       # 面向调用方的 API 文档
deploy/           # 部署相关文件全部放在这里
  deploy.sh           # 服务器一键安装 / 升级脚本（docker compose）
  docker-compose.yml  # 手动 compose 部署
  .env.example        # 配置模板（compose 部署与本地开发共用）
```

分层：`api.py` → `service.py` → `cloudflare.py` / `db.py`。路由只做参数解析和状态码，逻辑放在 service。

## 必须保持的业务约束

修改代码时不要破坏以下行为，测试覆盖了其中大部分：

1. **用户隔离**：所有按域名操作的 service 方法都必须先调用 `_owned(user_id, domain)`。
   域名不属于该用户时一律返回 `404 DOMAIN_NOT_FOUND`，**不能**用 403 或别的方式暴露"域名属于别人"。
2. **未知用户即新用户**：不存在的 `user_id` 不报错，`GET /users/{id}` 返回 `is_new: true`。
3. **用户 Token 与域名始终一致**：任何增删域名之后都要调用 `_sync_token(user_id)`——
   第一个域名时创建、之后更新资源范围、没有域名时删除。增删域名时只改权限范围，不改 Token 值。
4. **失败要回滚**：`add_domain` 在 Token 同步失败时会删除本地记录和新建的 Zone。新增会改动 Cloudflare 状态的
   多步操作时，要同样考虑中途失败的清理。
5. **同一用户的写操作串行**：修改某用户域名或 Token 的操作放在 `self._user_locks[user_id]` 里执行。
6. **域名先规范化**：外部传入的域名一律经过 `normalize_domain()`（小写、去尾点、IDNA）后再查库或调 Cloudflare。
7. **添加域名是幂等的**：同一用户重复添加返回 `200` 和已有记录；被他人占用返回 `409 DOMAIN_TAKEN`。

## 错误处理约定

- 业务错误抛 `AppError(status, CODE, message)`，响应格式为 `{"error": {"code", "message", "details?"}}`。
  错误码用大写下划线，新增错误码时同步更新 [docs/API.md](docs/API.md) 的错误码表。
- Cloudflare 调用失败抛 `CloudflareError`，由 `main.py` 统一转换：Cloudflare 400 → 400，404 → 404，其它 → 502。
  service 中需要区分时用 `exc.status_code` 或 `exc.codes`（Cloudflare 错误码集合）。
- FastAPI 自身的参数校验错误保持默认的 `422 {"detail": [...]}`，不要改格式（调用方已按此处理）。

## 测试

- 测试**不访问真实 Cloudflare**：`tests/test_api.py` 中的 `FakeCloudflare` 是 `CloudflareClient` 的内存替身，
  通过 `create_app(settings, cf_client=fake)` 注入。
- 给 `CloudflareClient` 新增方法时，必须在 `FakeCloudflare` 中实现同名方法，否则相关测试会报 `AttributeError`。
- 测试里的 `Settings` 一定要传 `_env_file=None`，并把 `database_path` 指向 `tmp_path`，避免读到本地 `.env` 或写到 `data/`。
- 新功能或修 bug 时补充 API 级测试（通过 `TestClient` 发请求，断言状态码、响应体，以及 `FakeCloudflare` 中的状态，
  例如 `token_zone_ids()`）。

## 数据库

- `db.py` 启动时执行 `CREATE TABLE IF NOT EXISTS`，**没有迁移机制**。修改表结构时必须兼容已部署的旧库
  （例如启动时检测缺失列再 `ALTER TABLE ... ADD COLUMN`），不要假设可以删库重建。
- `name_servers` 以 JSON 字符串存储；时间为 UTC ISO 8601（精确到秒）。
- 所有访问都经过 `Database._lock`；连接使用 autocommit（`isolation_level=None`）。

## 安全

- 用户 Cloudflare Token 明文存在 SQLite 中。**不要**在日志、异常信息或错误响应里输出任何 Token
  （Access Token、主 Token、用户 Token）。
- Access Token 比较使用 `hmac.compare_digest`，修改 `auth.py` 时保持常量时间比较。
- 不要提交 `.env`、`data/`、`*.db`（已在 `.gitignore` 中）。

## 修改时需要同步的地方

| 改动 | 同时更新 |
| --- | --- |
| 新增 / 修改接口、字段、错误码 | `docs/API.md`；README 的接口表 |
| 新增配置项（`config.py`） | `deploy/.env.example`、README 配置表；如部署时需要询问，还要改 `deploy/deploy.sh` |
| `deploy/docker-compose.yml` | `deploy/deploy.sh` 中内嵌的同一份 compose 内容（两者必须一致） |
| Dockerfile 中的端口、uid（10001）、数据路径 `/app/data` | `deploy/docker-compose.yml`、`deploy/deploy.sh` |
| 版本号 | 只改 `pyproject.toml`（`__version__` 从包元数据读取），然后运行 `uv lock` 并提交 `uv.lock` |

检查两份 compose 是否一致：

```bash
diff <(sed -n '/^name:/,$p' deploy/docker-compose.yml) <(sed -n "/<<'EOF'/,/^EOF/p" deploy/deploy.sh | sed '1d;$d' | sed -n '/^name:/,$p')
```

修改 `deploy/deploy.sh` 后至少运行 `bash -n deploy/deploy.sh`。脚本面向 Linux 服务器（会以 root 或 sudo 运行），
必须保证可重复执行：再次运行即升级，且不覆盖已有的 `.env` 和数据。

## CI / 发布

`.github/workflows/docker-publish.yml`：push 到 `main` 或打 `v*` tag 时，先运行 `uv run pytest -q`，
测试通过后构建 `linux/amd64` + `linux/arm64` 镜像，同时推送到 Docker Hub 和 GHCR。镜像标签只有两种：
推送到 `main` 只发布 `latest`；打 tag 只发布同名标签（如 `v0.2.0`）。tag 必须是 `vX.Y.Z` 且与 `pyproject.toml` 的版本一致，
否则 publish 任务失败。不要再加 `sha-*`、`X.Y` 等标签。
