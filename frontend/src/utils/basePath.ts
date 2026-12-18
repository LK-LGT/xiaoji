/**
 * 把站内路径拼到部署 base（VITE_BASE_PATH，默认 `/`）下。
 *
 * 子路径部署（如 `/perf/`）时，整页跳转不能用写死的 `/login`，
 * 否则会跳到站点根的另一个应用上。
 */
export function withBasePath(path: string): string {
  const base = import.meta.env.BASE_URL.replace(/\/+$/, '')
  return `${base}/${path.replace(/^\/+/, '')}`
}
