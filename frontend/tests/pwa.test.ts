import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const root = (path: string) => fileURLToPath(new URL(`../${path}`, import.meta.url))
const read = (path: string) => readFileSync(root(path), 'utf8')

const manifest = JSON.parse(read('public/manifest.webmanifest'))
const sw = read('public/sw.js')
const indexHtml = read('index.html')
const main = read('src/main.ts')
const pwa = read('src/utils/pwa.ts')
const appShell = read('src/components/AppShell.vue')
const nginx = read('nginx.conf')

test('manifest 声明可安装应用与中文字段', () => {
  assert.equal(manifest.name, '喜又人力资源智能体')
  assert.equal(manifest.short_name, '喜又人力资源')
  assert.equal(manifest.start_url, '/')
  assert.equal(manifest.scope, '/')
  assert.equal(manifest.display, 'standalone')
  assert.equal(manifest.lang, 'zh-CN')
  assert.equal(manifest.theme_color, '#2d776c')
})

test('manifest 提供 192/512 与 maskable 图标', () => {
  const icons = manifest.icons as Array<{ src: string; sizes: string; purpose?: string }>
  assert.ok(icons.some((icon) => icon.sizes === '192x192' && icon.purpose === 'any'))
  assert.ok(icons.some((icon) => icon.sizes === '512x512' && icon.purpose === 'any'))
  assert.ok(icons.some((icon) => icon.sizes === '512x512' && icon.purpose === 'maskable'))
  for (const icon of icons) {
    assert.ok(existsSync(root(`public${icon.src}`)), `缺少图标 ${icon.src}`)
  }
})

test('index.html 挂载 manifest、主题色与 iOS 桌面图标', () => {
  assert.match(indexHtml, /rel="manifest" href="%BASE_URL%manifest\.webmanifest"/)
  assert.match(indexHtml, /name="theme-color" content="#2d776c"/)
  assert.match(indexHtml, /rel="apple-touch-icon"/)
  assert.match(indexHtml, /apple-mobile-web-app-capable/)
})

test('Service Worker 不缓存鉴权接口，导航断网回退应用壳', () => {
  assert.match(sw, /pathname\.startsWith\('\/api\/'\)/)
  assert.match(sw, /pathname\.startsWith\('\/v1\/'\)/)
  assert.match(sw, /request\.mode === 'navigate'/)
  assert.match(sw, /networkFirst\(request, SHELL_CACHE, '\/index\.html'\)/)
  assert.match(sw, /skipWaiting\(\)/)
  assert.match(sw, /clients\.claim\(\)/)
})

test('只在生产构建注册 Service Worker，避免开发态缓存干扰 HMR', () => {
  assert.match(main, /initPwa\(\)/)
  assert.match(pwa, /const base = import\.meta\.env\.BASE_URL/)
  assert.match(pwa, /register\(`\$\{base\}sw\.js`, \{ scope: base \}\)/)
  assert.match(pwa, /if \(env\?\.PROD\) registerServiceWorker\(\)/)
})

test('顶部栏在浏览器允许时显示安装到桌面入口', () => {
  assert.match(appShell, /v-if="installAvailable"/)
  assert.match(appShell, /handleInstall/)
  assert.match(appShell, /promptInstall/)
  assert.match(appShell, /onInstallAvailability/)
  assert.match(appShell, /unsubscribeInstall\?\.\(\)/)
})

test('nginx 对 sw.js 与 manifest 禁用长缓存并设置正确类型', () => {
  assert.match(nginx, /location = \/sw\.js/)
  assert.match(nginx, /no-cache, no-store, must-revalidate/)
  assert.match(nginx, /application\/manifest\+json/)
})
