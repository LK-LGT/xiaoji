import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const root = (path: string) => fileURLToPath(new URL(`../../${path}`, import.meta.url))
const read = (path: string) => readFileSync(root(path), 'utf8')

const nginx = read('frontend/nginx.conf')
const compose = read('deploy/docker-compose.prod.yml')
const caddy = read('deploy/Caddyfile')
const envExample = read('deploy/.env.prod.example')
const deployScript = read('deploy/deploy.sh')

test('生产 nginx 同时反代 /api 与飞书 /v1 webhook', () => {
  assert.match(nginx, /location \/api\//)
  assert.match(nginx, /location \/v1\//)
  assert.match(nginx, /proxy_pass http:\/\/backend:8000\/v1\/;/)
  assert.match(nginx, /client_max_body_size 64m/)
})

test('生产编排只由 Caddy 暴露 80/443，不再公开 backend', () => {
  assert.match(compose, /caddy:/)
  assert.match(compose, /"443:443"/)
  assert.doesNotMatch(compose, /8000:8000/)
  assert.doesNotMatch(compose, /8800:8800/)
})

test('容器固定东八区，调度时刻不随服务器时区漂移', () => {
  assert.match(compose, /TZ: Asia\/Shanghai/)
  assert.match(compose, /PGTZ: Asia\/Shanghai/)
})

test('Caddy 终止 TLS 并反代到前端 nginx', () => {
  assert.match(caddy, /reverse_proxy frontend:80/)
  assert.match(caddy, /Strict-Transport-Security/)
  assert.match(caddy, /\{\$APP_DOMAIN\}/)
})

test('环境变量样例覆盖数据库、鉴权、飞书与三类定时同步', () => {
  for (const key of [
    'APP_DOMAIN',
    'POSTGRES_PASSWORD',
    'AUTH_TOKEN_SECRET',
    'AGENT_SHARED_SECRET',
    'FEISHU_APP_ID',
    'FEISHU_OAUTH_REDIRECT_URIS',
    'FEISHU_SYNC_ENABLED',
    'FEISHU_WORKDAY_SYNC_ENABLED',
    'FEISHU_ATTENDANCE_SYNC_ENABLED',
  ]) {
    assert.match(envExample, new RegExp(`^${key}=`, 'm'), `缺少 ${key}`)
  }
})

test('部署脚本会拒绝占位密钥并等待就绪', () => {
  assert.match(deployScript, /replace_with_/)
  assert.match(deployScript, /\/ready/)
  assert.match(deployScript, /https:\/\/\$\{APP_DOMAIN\}\/healthz/)
  for (const script of ['deploy.sh', 'backup.sh', 'restore.sh', 'rollback.sh', 'install-docker.sh']) {
    assert.ok(existsSync(root(`deploy/${script}`)), `缺少 ${script}`)
  }
})
