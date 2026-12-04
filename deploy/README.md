# 火山引擎部署手册

> 目标：在一台火山引擎 ECS 上，用 Docker Compose 拉起
> **PostgreSQL + backend + agent-service + frontend + Caddy(HTTPS)**，
> 并让 PWA 可以安装到桌面。

## 1. 服务器要求

| 项 | 建议 |
|---|---|
| 实例 | 火山引擎 ECS，Ubuntu 22.04 / Debian 12，2 核 4 GB 起 |
| 系统盘 | 40 GB 起 |
| 安全组 | 入方向放行 22、80、443（不要放行 5432/8000/8800） |
| 域名 | 一个 A 记录指向 ECS 公网 IP，例如 `perf.example.com` |
| 备案 | 中国大陆地域的 80/443 需要域名完成 ICP 备案 |
| 软件 | Docker Engine 24+、Docker Compose v2 |

> 没有域名时也可以先用 `http://公网IP:8080` 验证后端，但 **PWA 安装必须 HTTPS**，
> 正式使用建议直接配好域名。

## 2. 上传代码

服务器能访问 GitHub 时：

```bash
git clone https://github.com/LK-LGT/xiaoji.git framework
cd framework
```

服务器访问 GitHub 不稳定时，在本地打包上传（排除 node_modules、数据库、.env）：

```bash
# 本地
tar --exclude='.git' --exclude='node_modules' --exclude='frontend/dist' \
    --exclude='backend/data' --exclude='*.db' --exclude='.env' \
    -czf framework.tar.gz .
scp framework.tar.gz root@<服务器IP>:/opt/
# 服务器
mkdir -p /opt/framework && tar xzf /opt/framework.tar.gz -C /opt/framework
```

## 3. 安装 Docker

```bash
sudo ./deploy/install-docker.sh
# 非 root 用户需要重新登录，或直接 sudo -i
```

## 4. 配置环境变量

```bash
cd deploy
cp .env.prod.example .env.prod
chmod 600 .env.prod

# 生成密钥
openssl rand -hex 32     # POSTGRES_PASSWORD
openssl rand -base64 48  # AUTH_TOKEN_SECRET
openssl rand -base64 48  # AGENT_SHARED_SECRET
openssl rand -base64 48  # FEISHU_OAUTH_STATE_SECRET
```

编辑 `.env.prod`，至少填完：

- `APP_DOMAIN`、`ACME_EMAIL`
- `POSTGRES_PASSWORD`、`AUTH_TOKEN_SECRET`、`AGENT_SHARED_SECRET`
- `FEISHU_APP_ID`、`FEISHU_APP_SECRET`、`FEISHU_TENANT_ID`
- `FEISHU_OAUTH_REDIRECT_URIS=https://你的域名/feishu/callback`
- 飞书事件 Token：`FEISHU_APPROVAL_WEBHOOK_TOKEN`、`FEISHU_CONTACT_EVENT_TOKEN`、`FEISHU_BOT_EVENT_TOKEN`

> 生产默认 `PASSWORD_LOGIN_ENABLED=false`、`TEST_USERS_ENABLED=false`，
> 员工统一走飞书网页免登。**上线前先确认飞书 OAuth 能登录，并且至少一个账号有系统管理员角色**，
> 否则会出现「部署成功但没人能登录」。

## 5. 飞书后台配置

在飞书开放平台「事件与回调」中，把请求地址改为：

| 用途 | URL |
|---|---|
| 通讯录变更 | `https://你的域名/v1/feishu/contact/events` |
| 审批回调 | `https://你的域名/v1/feishu/approval/events` |
| 机器人 | `https://你的域名/v1/feishu/bot/events` |

「网页应用 → 重定向 URL」填：

```
https://你的域名/feishu/callback
```

必须与 `.env.prod` 的 `FEISHU_OAUTH_REDIRECT_URIS` **逐字一致**，然后发布应用版本。

## 6. 部署

```bash
cd deploy
./deploy.sh
```

脚本会：构建镜像 → 启动 PostgreSQL/backend/agent/frontend/Caddy →
等待 `/ready` → 等待 HTTPS 证书 → 打印容器状态。

首次启动 backend 会自动执行 `alembic upgrade head`，数据库是空库。

## 7. 验证

```bash
# 后端就绪（从容器内）
docker compose --env-file .env.prod -f docker-compose.prod.yml exec backend \
  python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/ready').read().decode())"

# 前端与 HTTPS
curl -I https://你的域名/
curl https://你的域名/healthz

# 容器状态
docker compose --env-file .env.prod -f docker-compose.prod.yml ps
```

浏览器打开 `https://你的域名`：

- 应跳到飞书登录；
- Chrome/Edge 地址栏出现安装图标，顶部栏出现「安装到桌面」；
- Lighthouse → PWA 可安装项通过。

## 8. 日常运维

```bash
cd deploy

# 日志
docker compose --env-file .env.prod -f docker-compose.prod.yml logs -f --tail=200 backend
docker compose --env-file .env.prod -f docker-compose.prod.yml logs -f --tail=100 caddy

# 备份（数据库 + 上传数据）
./backup.sh

# 恢复（会二次确认）
./restore.sh backups/perf-db-YYYYmmdd-HHMMSS.dump backups/perf-data-YYYYmmdd-HHMMSS.tar.gz

# 更新代码
git -C .. pull --ff-only
./deploy.sh

# 回滚到指定提交
./rollback.sh <git-commit>
```

### 定时备份（每天 03:30）

```bash
crontab -e
# 加入：
30 3 * * * cd /opt/framework/deploy && ./backup.sh >> backups/backup.log 2>&1
```

建议再把 `deploy/backups/` 同步到火山引擎对象存储（TOS）或另一台机器；
只放本机不算备份。

## 9. 常见问题

### 证书申请失败

- 域名 A 记录是否已生效：`dig +short 你的域名`；
- 安全组是否放行 80/443；
- 大陆服务器域名是否已备案；
- 看 `caddy` 日志：`docker compose ... logs caddy`；
- 80 被其它服务占用：`ss -lntp | grep ':80'`。

### 页面能开但接口 502

```bash
docker compose ... ps
docker compose ... logs --tail=100 backend
```

backend 未通过 `/ready` 时不会启动 frontend；先看迁移是否报错。

### 定时任务时间不对

`docker-compose.prod.yml` 已给 backend/postgres 设置 `TZ=Asia/Shanghai`；
排班/考勤调度用服务器本地时间，若改时区需同步修改 `TZ`。

### 飞书回调 503

对应端点的 Token 没配：

- `/v1/feishu/contact/events` → `FEISHU_CONTACT_EVENT_TOKEN`
- `/v1/feishu/approval/events` → `FEISHU_APPROVAL_WEBHOOK_TOKEN`
- `/v1/feishu/bot/events` → `FEISHU_BOT_EVENT_TOKEN`（留空回退审批 Token）

改完 `.env.prod` 后 `docker compose ... up -d` 让容器重建。

### 登录后提示无权限

生产走飞书免登，权限来自本地 `employee` 与角色表；
先确认组织同步已跑过（`FEISHU_SYNC_ENABLED=true`），且账号有 `system_admin` 或对应角色。

## 10. 数据说明

- PostgreSQL 数据在 Docker 卷 `perf_pgdata`；
- 上传/导出/知识库文件在 `perf_backend_data`；
- 本地 SQLite 的试点数据**不会自动导入**生产库。如需把当前 SQLite 数据带到服务器，
  用下面的一次性迁移脚本；不要直接复制 `.db` 文件到 PostgreSQL。

## 11. 从本地 SQLite 迁移试点数据

前提：生产库已经由 backend 启动时的 `alembic upgrade head` 建好（`/ready` 返回 200）。

1. 在本地把当前库复制一份（不要上传正在写入的库）：
   ```bash
   cp backend/data/perf.db /tmp/perf-20261204.db
   ```
2. 上传到服务器：
   ```bash
   scp /tmp/perf-20261204.db root@<服务器IP>:/root/perf-20261204.db
   ```
3. 在服务器 `deploy/` 目录执行：
   ```bash
   cd /opt/perf/deploy
   ./migrate-data.sh /root/perf-20261204.db
   ```
   脚本会停掉 backend/agent → 用后端容器执行
   `scripts/migrate_sqlite_to_pg.py` → 重新拉起服务。
   目标库已有数据、需要重置时加 `--truncate`（会清空业务表，先备份）。

4. 核对：
   ```bash
   docker compose --env-file .env.prod -f docker-compose.prod.yml exec postgres \
     psql -U perf -d perf -c "select count(*) from employee; select count(*) from attendance_record;"
   curl -fsS https://$APP_DOMAIN/ready
   ```

说明：

- 迁移脚本按 ORM 依赖顺序逐表复制，自动处理 `employee.manager_id` 自引用顺序；
- 当前库有 **28 条** `review_score_version` 外键孤儿（指向已删除的评分记录），
  `review_score_version` 带 append-only 触发器不能删，脚本用 `--skip-orphans` 跳过；
  最终行数校验按「源行数 - 跳过行数」比对；
- 迁移前请确认 `.env.prod` 的 `AUTO_CREATE_TABLES=false`，schema 只由 Alembic 管理；
- 生产首次启动会跑 `0051_migration_compat_columns`，把
  `pan_workload_file.fs_id` 扩为 BIGINT、`result.completion_status` 扩为 128 字符，
  否则真实数据会因列宽不足导入失败。
