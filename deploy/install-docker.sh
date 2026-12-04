#!/usr/bin/env bash
# 火山引擎 ECS（Ubuntu/Debian/CentOS）安装 Docker Engine + compose 插件。
# 用法：sudo ./install-docker.sh
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "请用 root 或 sudo 执行。" >&2
  exit 1
fi

if command -v docker >/dev/null 2>&1; then
  echo "Docker 已安装：$(docker --version)"
else
  echo "==> 安装 Docker（官方脚本）"
  curl -fsSL https://get.docker.com | sh
fi

systemctl enable --now docker

if ! docker compose version >/dev/null 2>&1; then
  echo "缺少 docker compose 插件，尝试安装。" >&2
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update && apt-get install -y docker-compose-plugin
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y docker-compose-plugin
  elif command -v yum >/dev/null 2>&1; then
    yum install -y docker-compose-plugin
  fi
fi

docker --version
docker compose version

echo
echo "如果当前登录用户不是 root，把用户加入 docker 组后重新登录："
echo "  usermod -aG docker <用户名>"
