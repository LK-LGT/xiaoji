# PWA 安装与部署说明

> 目标：让「成果计划系统」可以像桌面应用一样安装到 Windows / macOS / Android / iOS 桌面。
> 实现日期：2026-12-04。

## 1. 做了什么

- `frontend/public/manifest.webmanifest`：应用名称、图标、主题色、独立窗口模式；
- `frontend/public/sw.js`：Service Worker，缓存应用外壳，断网时仍能打开登录页；
- `frontend/public/icons/`：192、512、maskable 512、Apple Touch 180 四种图标；
- `frontend/index.html`：挂载 manifest、主题色、iOS 桌面图标与状态栏配置；
- `frontend/src/utils/pwa.ts`：生产构建注册 SW；捕获 `beforeinstallprompt`；
- `frontend/src/components/AppShell.vue`：浏览器允许安装时，顶部栏出现「安装到桌面」；
- `frontend/nginx.conf`：`/sw.js` 禁长缓存，`/manifest.webmanifest` 使用正确 MIME。

## 2. 安装方式

### Chrome / Edge（Windows、macOS、Android）

1. 用 Chrome 或 Edge 打开系统；
2. 地址栏右侧出现安装图标，或点击顶部栏「安装到桌面」；
3. 确认后，桌面/开始菜单会出现「成果计划」；
4. 以独立窗口打开，不显示浏览器地址栏。

### iOS Safari

1. 用 Safari 打开系统；
2. 点「分享」→「添加到主屏幕」；
3. 桌面出现图标，点击后以全屏模式打开。

> iOS 不支持 `beforeinstallprompt`，所以顶部栏不会显示「安装到桌面」按钮，这是预期行为。

## 3. 必须使用 HTTPS

Service Worker 和安装能力只在**安全上下文**生效：

- `https://你的域名` ✅
- `http://localhost` / `http://127.0.0.1` ✅（仅本机调试）
- `http://192.168.x.x` 或 `http://公网IP` ❌（浏览器不会注册 SW，也不会出现安装入口）

当前仓库里的 `frontend/nginx.conf` 只监听 80 端口。**如果生产环境通过 IP + HTTP 访问，需要先加 HTTPS**，常见做法：

1. 域名 + Let's Encrypt 证书，nginx 增加 443 server；
2. 公司统一反向代理/网关做 TLS 终止；
3. 内网测试可先用 `localhost` 或 `vite preview` 验证安装流程。

## 4. 本地验证

```bash
cd frontend
npm run build
npm run preview
# 打开 http://localhost:5181
```

在 Chrome DevTools：

- Application → Manifest：能看到名称、图标、start_url；
- Application → Service Workers：状态 activated；
- Lighthouse → PWA：可安装项通过。

## 5. 缓存边界

Service Worker **只缓存前端静态资源**，不缓存业务数据：

- `/api/*`、`/v1/*`、`/healthz`、`/ready`、`/docs`、`/openapi*` 一律走网络；
- 登录态、绩效、考勤等数据不会落进 Cache Storage；
- 发布新版本时修改 `sw.js` 顶部的 `VERSION`，旧缓存会在 activate 阶段清除；
- 导航请求网络优先，断网时回退缓存的 `index.html`。

## 6. 已知限制

- 首次安装后，后续版本更新由 SW 自动接管；用户刷新一次即可拿到新前端；
- 离线只能打开应用外壳，不能离线填报或查看业务数据；
- 图标目前是「成」字纯色图标，后续有品牌素材可直接替换 `public/icons/` 下同名文件。
