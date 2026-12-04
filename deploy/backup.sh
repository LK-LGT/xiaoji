#!/usr/bin/env bash
# 备份 PostgreSQL + 后端数据卷，默认保留 14 天。
# 用法：./backup.sh
set -euo pipefail
cd "$(dirname "$0")"

mkdir -p backups
STAMP="$(date +%Y%m%d-%H%M%S)"
COMPOSE=(docker compose --env-file .env.prod -f docker-compose.prod.yml)

echo "==> 备份 PostgreSQL"
"${COMPOSE[@]}" exec -T postgres pg_dump -U perf -d perf -Fc \
  > "backups/perf-db-${STAMP}.dump"

echo "==> 备份后端数据卷 /app/data"
"${COMPOSE[@]}" exec -T backend tar czf - -C /app data \
  > "backups/perf-data-${STAMP}.tar.gz"

echo "==> 清理 14 天前的备份"
find backups -maxdepth 1 -type f \( -name '*.dump' -o -name '*.tar.gz' \) \
  -mtime +14 -print -delete

echo "完成：backups/perf-db-${STAMP}.dump，backups/perf-data-${STAMP}.tar.gz"
