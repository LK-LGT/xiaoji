#!/usr/bin/env bash
# 从备份恢复数据库与后端数据卷。
# 用法：./restore.sh backups/perf-db-YYYYmmdd-HHMMSS.dump [backups/perf-data-....tar.gz]
set -euo pipefail
cd "$(dirname "$0")"

DB_FILE="${1:-}"
DATA_FILE="${2:-}"
if [[ -z "${DB_FILE}" || ! -f "${DB_FILE}" ]]; then
  echo "用法：./restore.sh backups/perf-db-*.dump [backups/perf-data-*.tar.gz]" >&2
  exit 1
fi

read -r -p "将覆盖当前数据库${DATA_FILE:+与 /app/data}，确认继续？输入 yes：" CONFIRM
if [[ "${CONFIRM}" != "yes" ]]; then
  echo "已取消。"
  exit 1
fi

COMPOSE=(docker compose --env-file .env.prod -f docker-compose.prod.yml)

echo "==> 停止应用容器（保留 postgres）"
"${COMPOSE[@]}" stop backend agent

echo "==> 恢复 PostgreSQL"
"${COMPOSE[@]}" exec -T postgres pg_restore -U perf -d perf --clean --if-exists < "${DB_FILE}"

if [[ -n "${DATA_FILE}" ]]; then
  if [[ ! -f "${DATA_FILE}" ]]; then
    echo "数据卷备份不存在：${DATA_FILE}" >&2
    exit 1
  fi
  echo "==> 恢复后端数据卷"
  "${COMPOSE[@]}" run --rm --no-deps -T backend \
    sh -c 'rm -rf /app/data/* && tar xzf - -C /app' < "${DATA_FILE}"
fi

echo "==> 重新启动"
"${COMPOSE[@]}" up -d
"${COMPOSE[@]}" ps
echo "恢复完成，请检查 /ready 与页面。"
