/**
 * PWA 安装与 Service Worker 注册。
 *
 * 只在生产构建注册 SW：开发模式下 SW 会缓存 /assets 与导航，
 * 干扰 Vite HMR，出现「改了代码页面不更新」。
 *
 * 安装提示由浏览器决定：Chrome/Edge 在满足条件时触发
 * beforeinstallprompt；iOS Safari 不支持该事件，需要在
 * 「分享 → 添加到主屏幕」里手动添加，因此按钮只在这些浏览器出现。
 */

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed'; platform: string }>
}

type InstallAvailabilityListener = (available: boolean) => void

let deferredPrompt: BeforeInstallPromptEvent | null = null
const availabilityListeners = new Set<InstallAvailabilityListener>()

function isStandalone(): boolean {
  if (typeof window === 'undefined') return false
  const navigatorWithStandalone = navigator as Navigator & { standalone?: boolean }
  return (
    window.matchMedia('(display-mode: standalone)').matches ||
    window.matchMedia('(display-mode: window-controls-overlay)').matches ||
    navigatorWithStandalone.standalone === true
  )
}

function notifyAvailability(): void {
  const available = canInstall()
  availabilityListeners.forEach((listener) => listener(available))
}

export function canInstall(): boolean {
  return deferredPrompt !== null && !isStandalone()
}

export function onInstallAvailability(listener: InstallAvailabilityListener): () => void {
  availabilityListeners.add(listener)
  return () => availabilityListeners.delete(listener)
}

export async function promptInstall(): Promise<'accepted' | 'dismissed' | 'unavailable'> {
  if (!deferredPrompt) return 'unavailable'
  const prompt = deferredPrompt
  deferredPrompt = null
  await prompt.prompt()
  const choice = await prompt.userChoice
  notifyAvailability()
  return choice.outcome
}

function registerServiceWorker(): void {
  if (!('serviceWorker' in navigator)) return
  window.addEventListener('load', () => {
    const base = import.meta.env.BASE_URL
    navigator.serviceWorker.register(`${base}sw.js`, { scope: base }).catch(() => {
      // 注册失败不影响正常使用；常见原因是非 HTTPS 或浏览器禁用了 SW。
    })
  })
}

export function initPwa(): void {
  if (typeof window === 'undefined') return

  window.addEventListener('beforeinstallprompt', (event) => {
    event.preventDefault()
    deferredPrompt = event as BeforeInstallPromptEvent
    notifyAvailability()
  })

  window.addEventListener('appinstalled', () => {
    deferredPrompt = null
    notifyAvailability()
  })

  const env = (import.meta as ImportMeta & { env?: { PROD?: boolean } }).env
  if (env?.PROD) registerServiceWorker()
}
