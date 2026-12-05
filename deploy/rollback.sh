#!/usr/bin/env bash
# 回滚代码到指定 git 版本并重新构建。
# 用法：./rollback.sh <git-ref>     例如 ./rollback.sh 6d7d5b4
set -euo pipefail
cd "$(dirname "$0")"

REF="${1:-}"
if [[ -z "${REF}" ]]; then
  echo "用法：./rollback.sh <git-ref>" >&2
  git -C .. log --oneline -10 >&2
  exit 1
fi

echo "==> 目标版本"
git -C .. log --oneline -1 "${REF}"

read -r -p "确认把生产代码切到 ${REF} 并重建？输入 yes：" CONFIRM
if [[ "${CONFIRM}" != "yes" ]]; then
  echo "已取消。"
  exit 1
fi

echo "⚠️  本脚本只回滚代码，不回滚数据库："
echo "    - 若目标版本的 alembic 版本低于当前库版本，backend 可能启动失败；"
echo "      先 ./backup.sh，必要时再 alembic downgrade 到目标版本。"
echo "    - 回滚后仓库处于 detached HEAD；回到开发线用：git -C .. checkout develop"

git -C .. checkout --detach "${REF}"
./deploy.sh
