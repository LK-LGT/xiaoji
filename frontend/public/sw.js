/*
 * 喜又人力资源智能体 Service Worker
 *
 * 目标只有一个：让应用可以「安装到桌面」，并在断网/弱网时还能打开外壳。
 * 不做离线业务：/api 与 /v1 一律走网络，避免把带权限的数据写进缓存。
 *
 * 缓存策略：
 * - 导航请求：网络优先，失败回退缓存的 index.html；
 * - 构建产物（/assets/）：stale-while-revalidate，文件名带 hash，可长期缓存；
 * - 图标/清单：stale-while-revalidate；
 * - 其余同源 GET：网络优先，不主动缓存。
 *
 * 发布新版本时改 VERSION 即可清掉旧缓存。
 */
const VERSION = '20261221-3'
const SHELL_CACHE = `perf-shell-${VERSION}`
const RUNTIME_CACHE = `perf-runtime-${VERSION}`
const SHELL_ASSETS = [
  '/',
  '/index.html',
  '/manifest.webmanifest',
  '/icons/icon-192.png',
  '/icons/icon-512.png',
  '/icons/icon-maskable-512.png',
  '/icons/apple-touch-icon.png',
]

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((cache) => cache.addAll(SHELL_ASSETS))
      .then(() => self.skipWaiting()),
  )
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key !== SHELL_CACHE && key !== RUNTIME_CACHE)
            .map((key) => caches.delete(key)),
        ),
      )
      .then(() => self.clients.claim()),
  )
})

function isBypassed(url) {
  return (
    url.pathname.startsWith('/api/') ||
    url.pathname.startsWith('/v1/') ||
    url.pathname === '/healthz' ||
    url.pathname === '/ready' ||
    url.pathname === '/docs' ||
    url.pathname.startsWith('/openapi')
  )
}

async function networkFirst(request, cacheName, fallbackKey) {
  const cache = await caches.open(cacheName)
  try {
    const response = await fetch(request)
    if (response && response.ok) {
      cache.put(fallbackKey || request, response.clone())
    }
    return response
  } catch (error) {
    const cached = await cache.match(fallbackKey || request)
    if (cached) return cached
    throw error
  }
}

async function staleWhileRevalidate(request, cacheName) {
  const cache = await caches.open(cacheName)
  const cached = await cache.match(request)
  const network = fetch(request)
    .then((response) => {
      if (response && response.ok) cache.put(request, response.clone())
      return response
    })
    .catch(() => undefined)
  return cached || (await network) || Response.error()
}

self.addEventListener('fetch', (event) => {
  const { request } = event
  if (request.method !== 'GET') return

  const url = new URL(request.url)
  if (url.origin !== self.location.origin) return
  if (isBypassed(url)) return

  if (request.mode === 'navigate') {
    event.respondWith(networkFirst(request, SHELL_CACHE, '/index.html'))
    return
  }

  if (url.pathname.startsWith('/assets/')) {
    event.respondWith(staleWhileRevalidate(request, RUNTIME_CACHE))
    return
  }

  if (url.pathname.startsWith('/icons/') || url.pathname === '/manifest.webmanifest') {
    event.respondWith(staleWhileRevalidate(request, RUNTIME_CACHE))
  }
})
