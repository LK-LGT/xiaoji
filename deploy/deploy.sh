#!/usr/bin/env bash
# 一键构建并启动生产编排。
# 用法：./deploy.sh
set -euo pipefail
cd "$(dirname "$0")"

if [[ ! -f .env.prod ]]; then
  echo "缺少 .env.prod：先 cp .env.prod.example .env.prod 并填写。" >&2
  exit 1
fi

if grep -q "replace_with_" .env.prod; then
  echo ".env.prod 里仍有 replace_with_ 占位符，请先生成真实密钥。" >&2
  exit 1
fi

if ! docker info >/dev/null 2>&1; then
  echo "Docker 未运行或当前用户无权限；先执行 install-docker.sh 并重新登录。" >&2
  exit 1
fi

APP_DOMAIN="$(grep -E '^APP_DOMAIN=' .env.prod | tail -1 | cut -d= -f2- | tr -d '\r')"
if [[ -z "${APP_DOMAIN}" || "${APP_DOMAIN}" == "perf.example.com" ]]; then
  echo "APP_DOMAIN 仍是示例值，请改成已解析到本机的域名。" >&2
  exit 1
fi

COMPOSE=(docker compose --env-file .env.prod -f docker-compose.prod.yml)

# 先确认域名能解析，再花时间构建 —— 否则 Caddy 申请证书会失败，
# 而且 Let's Encrypt 对同一域名的失败次数有频率限制（5 次/小时）。
echo "==> 检查域名解析 ${APP_DOMAIN}"
RESOLVE_OK=0
if command -v getent >/dev/null 2>&1 \
  && getent hosts "${APP_DOMAIN}" >/dev/null 2>&1; then
  RESOLVE_OK=1
else
  for PY in python3 python; do
    command -v "${PY}" >/dev/null 2>&1 || continue
    if "${PY}" -c "import socket,sys; socket.getaddrinfo(sys.argv[1], None)" "${APP_DOMAIN}" >/dev/null 2>&1; then
      RESOLVE_OK=1
      break
    fi
  done
fi
if [[ "${RESOLVE_OK}" != "1" ]]; then
  echo "域名 ${APP_DOMAIN} 当前无法解析。" >&2
  echo "请先在 DNS 服务商添加 A 记录指向本机公网 IP，解析生效后再执行。" >&2
  echo "（大陆地域还需完成 ICP 备案，80/443 才可用。）" >&2
  exit 1
fi

echo "==> 构建镜像"
"${COMPOSE[@]}" build

echo "==> 启动服务"
"${COMPOSE[@]}" up -d --remove-orphans

echo "==> 等待后端迁移与健康检查（最长 3 分钟）"
for i in $(seq 1 36); do
  if "${COMPOSE[@]}" exec -T backend \
    python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/ready')" \
    >/dev/null 2>&1; then
    echo "后端 /ready 通过"
    break
  fi
  if [[ "$i" == "36" ]]; then
    echo "后端 3 分钟未就绪，输出最近日志：" >&2
    "${COMPOSE[@]}" logs --tail=120 backend >&2
    exit 1
  fi
  sleep 5
done

echo "==> 等待 HTTPS 证书（最长 2 分钟）"
for i in $(seq 1 24); do
  if curl -fsS -o /dev/null "https://${APP_DOMAIN}/healthz"; then
    echo "HTTPS 访问正常：https://${APP_DOMAIN}"
    break
  fi
  if [[ "$i" == "24" ]]; then
    echo "HTTPS 暂未就绪。按顺序排查：" >&2
    echo "  1) DNS：dig +short ${APP_DOMAIN} 是否为本机公网 IP（Cloudflare 橙云需改为 DNS only）；" >&2
    echo "  2) 安全组/防火墙：80 与 443 是否对公网放行（ACME HTTP-01 需要 80）；" >&2
    echo "  3) ICP 备案：大陆地域未备案时 80/443 会被拦截；" >&2
    echo "  4) Caddy 日志见下（证书申请失败会写明具体原因）。" >&2
    "${COMPOSE[@]}" logs --tail=80 caddy >&2
    echo "服务已拉起，修复上面问题后重跑 ./deploy.sh 即可，无需 down。" >&2
    exit 1
  fi
  sleep 5
done

echo
echo "部署完成。"
"${COMPOSE[@]}" ps
echo
echo "常用命令："
echo "  查看日志：docker compose --env-file .env.prod -f docker-compose.prod.yml logs -f --tail=100"
echo "  备份：    ./backup.sh"
echo "  重启：    docker compose --env-file .env.prod -f docker-compose.prod.yml restart"
