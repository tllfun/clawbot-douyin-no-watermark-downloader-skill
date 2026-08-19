---
name: douyin-download
description: "Use when user sends a Douyin (抖音) share link. Parse, download watermark-free video and send it back via MEDIA."
version: 1.1.0
author: user
platforms: [linux]
metadata:
  hermes:
    tags: [douyin, video, download, media]
    related_skills: []
---

# 抖音无水印视频下载 Skill

## 触发条件

用户发送的文本中包含抖音分享链接，格式如：
- `https://v.douyin.com/xxxxx/`（短码支持连字符）
- `https://www.douyin.com/video/xxxxx`
- `https://www.iesdouyin.com/share/video/xxx/`

## 背景：原理与反爬现状（2026-08 实测）

### 核心原理

1. 分享短链 → HTTP 302 → `https://www.iesdouyin.com/share/video/{aweme_id}/?...`（aweme_id 从 Location 提取）
2. 视频元数据里**同时存在**无水印直链（`play_addr.url_list`）与水印直链（`download_addr`），指向不同 CDN 文件
3. "去水印" = 取对 play_addr 直链下载，**不需要转码/不需要算法处理**
4. Web API：`/aweme/v1/web/aweme/detail/?aweme_id=...` 返回完整元数据，需要 Cookie

### 2026-08 实测反爬现状（curl 逐条验证过）

| 路径 | 结果 |
|---|---|
| 分享页 SSR 直取 | ❌ 数据抽空：`window._ROUTER_DATA` 里 `video_layout: null`，元数据要 JS 执行后才拉取 |
| Web API 无签名直调 | ❌ 返回 `blocked` |
| 云 IP（数据中心）访问 douyin.com | ⚠️ 200 但**不种任何 cookie**（连匿名 ttwid 都拿不到） |
| hellotik.app `/api/parse` | ❌ `MISSING_TICKET` + `securityDialog: true`（每次页面加载生成安全票据，绕过页面直调必拒） |
| tikwm.com 免费 API | ❌ Cloudflare 403（Attention Required） |
| api.douyin.wtf（Evil0ctal 在线演示） | ❌ 空响应（不可靠） |
| **带真实浏览器 Cookie 直调 Web API** | ✅ **本 skill 当前方案**（无需 a_bogus 签名） |

**结论**：2026 年抖音已封死"数据中心 IP + 无状态脚本"这条路。免费在线解析站都能用，但都有 ticket/扫码/CF 反制，不适合自动化复用。

## 步骤

### 1. 解析并下载

从用户消息中提取抖音链接，调用脚本：

```bash
python3 <skill_dir>/scripts/douyin_download.py "<用户消息>" --output <平台允许目录>
```

脚本输出：
- 视频元数据（作者、标题）
- 无水印直链
- 下载路径
- `DOWNLOAD_PATH:/path/to/video.mp4`（文件路径标记）

### 2. 平台适配（关键步骤）

脚本下载的视频保存在 `--output` 指定的目录中。**脚本本身不关心平台，只负责解析和下载，发送由调用者负责。**

**Hermes 微信 iLink 平台**：文件必须位于 `~/.hermes/cache/images/` 目录下才能通过 MEDIA 发送，因此调用时指定：

```bash
python3 scripts/douyin_download.py "<链接>" -o ~/.hermes/cache/images
```

然后获取 `DOWNLOAD_PATH:` 输出，在回复中写 `MEDIA:<路径>` 发送。

**其他平台**：根据各自平台的文件发送机制，将文件复制到对应允许的目录（或直接引用）后发送。

### 3. 发送

在回复中包含 `MEDIA:/path/to/file` 来发送视频文件。如果文件超过 20MB，建议先压缩（ffmpeg 压到 720p）再发送。

## 脚本

- `scripts/douyin_download.py` — 核心解析+下载脚本
- `config/cookie.txt` — 抖音 Cookie 配置（**不进 git**，凭据不入版本库）
- `references/douyin-2026-08-findings.md` — 完整实测记录（hellotik 逆向细节、各 API 返回原文、时间线、方案对比表）
- `references/douyin-script-review-2026-08.md` — 已部署脚本代码审查（P1 健壮性弱点 + 逐条修复方案），下载失败报 JSONDecodeError 或"API 返回空数据"时先看这里；修复需用户确认

## 依赖清单

| 依赖 | 类型 | 说明 |
|---|---|---|
| Python 3.8+ | 运行时 | |
| `aiohttp` | pip 包 | 需手动安装：`pip install aiohttp` |
| `config/cookie.txt` | 配置 | 关键 Cookie 字段：__ac_nonce / __ac_signature / s_v_web_id / ttwid / passport_csrf_token |
| 抖音 CDN 防盗链 | 外部 | 脚本已通过 Referer 头处理 |

## Cookie 获取方式

1. 手机/电脑浏览器打开 `https://www.douyin.com/`
2. F12 开发者工具 → Application → Cookies → `douyin.com`
3. 复制关键字段：`__ac_nonce`、`__ac_signature`、`s_v_web_id`、`ttwid`、`passport_csrf_token`
4. 填入 `config/cookie.txt`，分号连接成一行

### Cookie 维护

- **ttwid**：可程序化自动获取（调 `ttwid.bytedance.com` 注册接口，`Max-Age=31536000` 即 1 年有效）
- **s_v_web_id / __ac_nonce / __ac_signature**：必须从浏览器获取（数据中心 IP 无法自动获取）
- 失效时用户只需重新复制一次（频率：数周~数月，取决于风控强度）
- 建议用 cron 定期测试 API 返回，发现失效时提示用户

## 与 Evil0ctal/Douyin_TikTok_Download_API 的关系

本 skill 没有启动完整的项目，但**使用了它的核心能力**：
- `pip install douyin-tiktok-scraper` 可选安装（该库内置 a_bogus 签名算法和 msToken 生成）
- 当前脚本未直接依赖该库，因为实测发现带上 Cookie 后不需要 a_bogus 签名也能调通 API
- 如果抖音风控升级（必须签名才能过），可以随时改一行代码接回库的签名算法，不需要重新部署

## Pitfalls（实测经验）

- 短链重定向用**移动端 UA**（如 iPhone Safari UA）更稳；桌面 UA 可能得到不同跳转
- 短码含连字符（如 `ogbfp4Jj_H8`），提取正则必须是 `[\w-]+` 而非 `[\w]+`
- aweme_id 从 302 Location 的 `/share/video/{id}/` 提取（正则 `share/video/(\d+)`）
- **MEDIA 发送要求文件在 `~/.hermes/cache/images/` 目录下**（iLink allowlist）；不要用 `videos/` 目录
- 抖音 CDN 防盗链：下载请求必须带 `Referer: https://www.douyin.com/`，否则 403
- **先 curl 验证当前反爬状态再动手**——抖音风控随版本升级，方案可能在数月后失效
- 用户提供 Cookie 时：只需要 ttwid/msToken 等匿名值，**不要向用户索要登录态凭证**（sessionid 等），隐私边界
- 免费站逆向：Next.js 站的 API 端点藏在 JS chunk 里（`fetch("/api/parse")` 之类），但通常有 ticket 校验；反制成本高，别投入太多
- 微信 iLink 视频发送限制未完全实测（6.3MB 能发但用户未确认收到）；>20MB 建议用 ffmpeg 压 720p/crf28
- 同一视频重复下载会生成同名文件：iLink 按文件名去重，重发时需改名（脚本暂未自动加时间戳，见 references/douyin-script-review-2026-08.md P1-4）

## 已知限制

- Cookie 有效期不定（数周至数月），失效后需重新从浏览器复制
- 当前仅支持公开视频，不支持私密/关注可见视频
- 平台适配依赖：发送文件需复制到对应平台的 allowlist 目录（如 Hermes 微信 iLink 需 `~/.hermes/cache/images/`）
- 微信 iLink 视频大小限制未完全明确，超 20MB 建议压缩