/**
 * 组织身份变更检测（工作台自动切换的前端判据）。
 *
 * ⚠️ **为什么需要这个判据**
 * 工作台不是人工分配的：后端每次 `/auth/me` 都按数据库里的
 * 部门 / 汇报线 / 管理范围实时推导角色与权限
 * （`backend/app/services/role_vocabulary.py::derive_roles`）。
 * 飞书组织同步完成后，同一个人可能从「员工」变成「直属领导」或
 * 「部门负责人」，也可能因为部门调动而增减功能板块。
 *
 * 但前端把 `/auth/me` 缓存在 Pinia 里，页面不刷新就一直是旧身份。
 * 这里提供一个**稳定的身份指纹**：窗口重新获得焦点时重拉 `/auth/me`，
 * 只有指纹真的变了才提示用户切换工作台，避免每次聚焦都打扰。
 *
 * ⚠️ **为什么指纹不包含姓名、岗位、部门名**
 * 这些变化不影响「进哪个工作台」；如果纳入，改个名字也会弹提示。
 * 指纹只取真正决定工作台的三样东西：
 * - `roles` —— 员工 / 主管 / 部门负责人 / HR / 管理员；
 * - `modules` —— 所属部门开通了哪些功能板块；
 * - `permissions` —— 后端最终下发的权限点（菜单与路由的判据）。
 */

export interface IdentitySnapshot {
  roles?: readonly string[]
  modules?: readonly string[]
  permissions?: readonly string[]
}

function sortedKey(values?: readonly string[]): string {
  return [...(values ?? [])].sort().join(',')
}

/**
 * 生成身份指纹。
 *
 * 数组顺序不影响结果（后端两次下发顺序可能不同），
 * 空值统一成空串，便于直接比较。
 */
export function buildIdentitySignature(user: IdentitySnapshot | null | undefined): string {
  if (!user) return ''
  return [
    sortedKey(user.roles),
    sortedKey(user.modules),
    sortedKey(user.permissions),
  ].join('|')
}

/**
 * 是否应该提示「身份已更新」。
 *
 * 任一侧为空都返回 false：
 * - 首次加载时旧指纹为空，不该弹提示；
 * - 接口失败导致新指纹为空时，也不能误报。
 */
export function identityChanged(previous: string, next: string): boolean {
  return Boolean(previous) && Boolean(next) && previous !== next
}
