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
- `config/cookie.txt` — 抖音 Cookie 配置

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

## 与 Evil0ctal/Douyin_TikTok_Download_API 的关系

本 skill 没有启动完整的项目，但**使用了它的核心能力**：
- `pip install douyin-tiktok-scraper` 可选安装（该库内置 a_bogus 签名算法和 msToken 生成）
- 当前脚本未直接依赖该库，因为实测发现带上 Cookie 后不需要 a_bogus 签名也能调通 API
- 如果抖音风控升级（必须签名才能过），可以随时改一行代码接回库的签名算法，不需要重新部署

## 已知限制

- Cookie 有效期不定（数周至数月），失效后需重新从浏览器复制
- 当前仅支持公开视频，不支持私密/关注可见视频
- 平台适配依赖：发送文件需复制到对应平台的 allowlist 目录（如 Hermes 微信 iLink 需 `~/.hermes/cache/images/`）
- 微信 iLink 视频大小限制未完全明确，超 20MB 建议压缩