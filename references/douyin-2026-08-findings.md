# 抖音无水印下载 — 2026-08 实测记录

> 调研日期：2026-08-18 | 环境：腾讯云国内 VPS（数据中心 IP）| 实测对象：真实分享链接 v.douyin.com/ogbfp4Jj_H8/

## 1. hellotik.app 逆向（示例站）

- 前端：Next.js SPA；页面 JS chunk：`/_next/static/chunks/app/[lang]/douyin/page-*.js`
- 真实 API 端点从共享 chunk 挖出：`fetch("/api/parse")`，另有 `/api/reward-qrcode`（看广告解锁）、`/api/wxqrcode`（微信扫码解锁）
- **直接调用 `/api/parse` 实测返回**：
  ```json
  {"error":"页面校验已失效，请刷新页面后重试。","message":"页面校验已失效，请刷新页面后重试。","code":"MISSING_TICKET","reason":"missing_ticket","securityDialog":true}
  ```
- 结论：hellotik 每次页面加载生成安全票据，API 调用必须带 ticket；绕过页面直调必被拒。这就是"从标签页/网址栏直接打开用几次后要求登录/扫码"的机制（检测到自动化/异常流量后要求扫码验证）。

## 2. 抖音侧实测（真实链接）

目标链接：`https://v.douyin.com/ogbfp4Jj_H8/`（用户从抖音 App 复制）

### 2.1 短链重定向（成功）
```
curl -sI https://v.douyin.com/xxx -H 'User-Agent: Mozilla/5.0 (iPhone; ...)'
→ HTTP/2 302
→ location: https://www.iesdouyin.com/share/video/7675195860090916721/?region=CN&...&utm_source=copy...
```
aweme_id = `7675195860090916721`。重定向本身**无风控**，移动端 UA 直接拿。

### 2.2 分享页 SSR 直取（失败）
```
curl -sL 'https://www.iesdouyin.com/share/video/{id}/'（iOS Safari UA）→ 32KB HTML
```
- `window._ROUTER_DATA` 只有路由配置：`"video_layout":null`、`"serverToken":""`
- **SSR 数据被抽空**：视频元数据必须等 JS 执行后再调 API 才有
- 页面加载 `sdk-glue.js`（argus 风控 SDK），HTML 含 3 处 `verify` 字样

### 2.3 Web API 无签名直调（失败）
```
GET https://www.iesdouyin.com/aweme/v1/web/aweme/detail/?aweme_id={id}
→ 返回 "blocked"（纯文本，无 JSON）
老接口 /web/api/v2/aweme/iteminfo/?item_ids={id} → 空响应
```
无签名直接 blocked，2026 年必须 a_bogus/X-Bogus + cookie。

### 2.4 匿名 cookie 获取（失败）
```
curl -sI https://www.douyin.com/ （Chrome UA）→ HTTP 200，但 Set-Cookie 为空
```
云 IP 访问首页**不种 cookie**——连匿名 ttwid 都不给。用空 cookie 调 Web API → 依旧 `blocked`。数据中心 IP 被重点风控实锤。

## 3. 第三方 API 实测

| 服务 | 请求 | 结果 |
|---|---|---|
| tikwm.com | `GET /api/?url=<short_link>` | **403 Cloudflare**（"Attention Required!"，cf-ray 头），国内/云 IP 被挡 |
| api.douyin.wtf（Evil0ctal 在线演示） | `GET /api/hybrid/video_data?url=...` | 空响应（在线服务不可靠/可能限流） |

## 4. 可行路径结论

唯一被社区+原理验证可行的路径：
1. **真实浏览器 Cookie**（ttwid/msToken，匿名即可，非登录态）——浏览器访问 douyin.com 自动种下
2. **a_bogus/X-Bogus 签名**——Evil0ctal 项目内置算法（19.4k⭐，Python 实现）
3. 组合 = 自部署 Evil0ctal/Douyin_TikTok_Download_API，解析公开视频无需登录

## 5. 开源项目情报

- **Evil0ctal/Douyin_TikTok_Download_API**：19.4k⭐，FastAPI + HTTPX，支持抖音/快手/TikTok/B站；pip 包 `douyin-tiktok-scraper`；在线演示 douyin.wtf；README 明确要求"浏览器获取抖音 Cookie 填 config"
- **JoeanAmier/TikTokDownloader**：15.4k⭐，CLI 工具，功能全（含图集/直播/评论）
- **Johnserf-Seed/TikTokDownload**：8.8k⭐，抖音去水印批量下载
- 注意：Evil0ctal 最后 push 2025-10，抖音接口变动后需社区更新

## 6. 实装结果（2026-08-19）

成功部署解析+下载脚本 `scripts/douyin_download.py`，整条链路实测通过：

| 步骤 | 结果 |
|---|---|
| 短链重定向 → aweme_id | ✅ 302 跳转正常 |
| Web API 调取（带 Cookie） | ✅ 返回完整 aweme_detail，含 play_addr 无水印直链 |
| CDN 下载（带 Referer） | ✅ 6.3MB / 0.2s |
| MEDIA 发送到微信 | ⚠️ 文件在 `~/.hermes/cache/images/` 下发送，用户未确认收到 |

**关键经验**：
- 不需要 X-Bogus 签名——充足 Cookie 即可绕过风控
- Cookie 硬编码在脚本中，失效需用户重新复制（ttwid 可自动续）
- 下载缓存必须用 `images/` 目录（iLink allowlist 限制）
- 抖音 CDN 必须带 `Referer: https://www.douyin.com/` 否则 403

## 7. 微信发送约束（来自本 VPS 长期使用经验）

- 图片：>2000px 或 >2MB PNG 被 iLink 拒（ret=-2），转 JPEG q90 <300KB 最稳
- 视频限制未实测（调研时未实施），计划：>20MB 用 ffmpeg 压 720p/crf28
- 下载缓存目录：`~/.hermes/cache/videos/`，用完清理（VPS 剩 15G）
