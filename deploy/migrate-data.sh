#!/usr/bin/env bash
# 把本地 SQLite 试点数据导入生产 PostgreSQL。
#
# 用法（在服务器 deploy/ 目录，且已按 README 配置 .env.prod）：
#   ./migrate-data.sh /path/to/perf.db
#
# 说明：
# - 目标库应已由 backend 启动时的 alembic upgrade head 建好；
# - 默认不清空目标库；需要重置时显式追加 --truncate；
# - 脚本会自动停掉 backend/agent，导入完成后重新拉起；
# - --skip-orphans 会跳过 28 条指向已删除评分记录的 review_score_version 历史行。
set -euo pipefail
cd "$(dirname "$0")"

if [[ $# -lt 1 || ! -f "$1" ]]; then
  echo "用法: $0 /path/to/perf.db [--truncate]" >&2
  exit 1
fi
SQLITE_FILE="$(realpath "$1")"
shift

if [[ ! -f .env.prod ]]; then
  echo "缺少 deploy/.env.prod，请先从 .env.prod.example 复制并填写。" >&2
  exit 1
fi

COMPOSE=(docker compose --env-file .env.prod -f docker-compose.prod.yml)

echo "==> 启动 PostgreSQL"
"${COMPOSE[@]}" up -d postgres

echo "==> 停止 backend / agent，避免导入过程中写入"
"${COMPOSE[@]}" stop backend agent || true

echo "==> 导入 $SQLITE_FILE"
"${COMPOSE[@]}" run --rm \
  -v "$SQLITE_FILE:/import/perf.db:ro" \
  backend sh -c \
  'python scripts/migrate_sqlite_to_pg.py --sqlite /import/perf.db --pg-url "$DATABASE_URL" --skip-orphans '"$*"

echo "==> 重新启动 backend / agent"
"${COMPOSE[@]}" up -d

echo "完成。检查：curl -fsS https://\$APP_DOMAIN/ready"
