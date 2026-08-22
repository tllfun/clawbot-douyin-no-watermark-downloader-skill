---
name: clawbot-douyin-no-watermark-downloader-skill
description: "Use when user sends a Douyin (抖音) share link. Parse, download watermark-free video/image (图集/实况图) and send back via MEDIA."
version: 2.4.0
author: user
platforms: [linux]
metadata:
  hermes:
    tags: [douyin, video, image, download, media]
    related_skills: []
---

# 抖音无水印视频/图片下载 Skill

## 触发条件

用户发送的文本中包含抖音分享链接，格式如：
- `https://v.douyin.com/xxxxx/`（短码支持连字符）
- `https://www.douyin.com/video/xxxxx`
- `https://www.douyin.com/note/xxxxx`（图集/实况图作品）
- `https://www.iesdouyin.com/share/video/xxx/`
- `https://www.iesdouyin.com/share/user/{sec_uid}`（**用户主页**：v2.2.0+ 仅获取主页信息文本，不下载文件）

## 背景：原理与反爬现状（2026-08 实测）

### 核心原理

1. 分享短链 → HTTP 302 → `https://www.iesdouyin.com/share/{video|note}/{aweme_id}/?...`（aweme_id 从 Location 提取；**图集是 note 路径**）
2. 视频元数据里**同时存在**无水印直链（`play_addr.url_list`）与水印直链（`download_addr`），指向不同 CDN 文件
3. "去水印" = 取对 play_addr 直链下载，**不需要转码/不需要算法处理**
4. Web API：`/aweme/v1/web/aweme/detail/?aweme_id=...` 返回完整元数据，需要 Cookie
5. **图集/实况图作品**：元数据在**顶层 `images` 数组**（`aweme_type=0`，不能靠 aweme_type 判定）；每张图的静图直链在 item 的 `url_list`（webp/jpeg 镜像，无水印），带水印版在 `download_url_list`；item 带 `video` 字段（有 `play_addr`）即为**实况图/动态图**
6. **API aid 参数**：`aid=6383` 才能返回图集/图文笔记内容（`aid=1128` 会过滤图片内容，返回 `filter_reason="images_base"`）——脚本默认用 6383，已正确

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
- 作品元数据（作者、标题）
- 类型（视频 / 图集 / 实况图）
- 无水印直链
- 下载路径
- `DOWNLOAD_PATH:/path/to/file`（文件路径标记，**视频 1 个、图集每张图各 1 个**，逐行输出）

### 2. 平台适配（关键步骤）

脚本下载的视频保存在 `--output` 指定的目录中。**脚本本身不关心平台，只负责解析和下载，发送由调用者负责。**

**Hermes 微信 iLink 平台**：文件必须位于 `~/.hermes/cache/images/` 目录下才能通过 MEDIA 发送，因此调用时指定：

```bash
python3 scripts/douyin_download.py "<链接>" -o ~/.hermes/cache/images
```

然后获取 `DOWNLOAD_PATH:` 输出，在回复中写 `MEDIA:<路径>` 发送。

**其他平台**：根据各自平台的文件发送机制，将文件复制到对应允许的目录（或直接引用）后发送。

### 3. 发送

- **视频**：在回复中包含 `MEDIA:/path/to/file` 发送。如果文件超过 20MB，建议先压缩（ffmpeg 压到 720p）再发送。
- **图集**：每张图一个 `MEDIA:<路径>`（微信一次只能发一个附件，多张图逐条发送或打包）。
- **实况图（动态图）**：v2.0.0 仅下载静态图，动态视频暂不下（后续版本支持）；发送前先转 JPEG 压缩（微信 iLink 拒 >2000px 或 >2MB 的 PNG，JPEG q90 <300KB 最稳）。

## 脚本

- `scripts/douyin_download.py` — 核心解析+下载脚本
- `config/config.json` — 配置：嵌套 cookie 对象 + output_dir（**不进 git**，勿提交；从 example 复制）
- `config/config.example.json` — 配置模板（**进 git**）：cp 一份改为 config.json 填入真实 Cookie 即可用
- `references/douyin-2026-08-findings.md` — 完整实测记录（hellotik 逆向细节、各 API 返回原文、时间线、方案对比表）
- `references/douyin-script-review-2026-08.md` — 已部署脚本代码审查（P1 健壮性弱点 + 逐条修复方案），下载失败报 JSONDecodeError 或"API 返回空数据"时先看这里；**P1/P2 已在 v1.3.0/v1.4.0 全部修复**

## 存储与清理（pcs 与 3 天自动删除）

**核心规则**：
- **抖音下载的所有文件**（视频/图片/实况）默认放在 `~/.hermes/cache/images/`，**超过 3 天自动删除**（无例外）
- **pcs = `~/picture/`**（用户约定的别名）：**永久保留目录，永不清理**——只有用户明确要求复制到 pcs 的文件才放这里
- 下载流程：下载到 cache/images → 发送给用户 → **不主动移入 pcs**；用户说"放到 pcs/保留"时才 `mv` 过去

**自动清理**：cronjob `pcs-autoclean`（每天 03:00）运行 `scripts/douyin_cleanup.py --days 3`，删除 cache/images 中超过 3 天的文件
- 手动清理：`python3 ~/.hermes/scripts/douyin_cleanup.py --dry-run` 预览 / 不加 --dry-run 执行
- **脚本内置安全护栏**：`--dir ~/picture` 会拒绝执行（pcs 永不清理）

## 依赖清单

| 依赖 | 类型 | 说明 |
|---|---|---|
| Python 3.10+ | 运行时 | 用了 PEP 604 联合类型语法（`str \| None`） |
| `aiohttp` | pip 包 | 需手动安装：`pip install aiohttp` |
| `douyin-tiktok-scraper` | pip 包 | **v2.3.0+ 用户主页作品列表需要**（内置 X-Bogus.js 签名）；运行时从 site-packages 读取 JS，不复制进仓库 |
| Node.js | 运行时 | execjs 编译 X-Bogus.js 需要（`which node` 验证） |
| `config/config.json` | 配置 | 嵌套 cookie 对象（__ac_nonce / __ac_signature / s_v_web_id / ttwid / passport_csrf_token）+ output_dir |
| 抖音 CDN 防盗链 | 外部 | 脚本已通过 Referer 头处理 |

## Cookie 获取方式

1. 手机/电脑浏览器打开 `https://www.douyin.com/`
2. F12 开发者工具 → Application → Cookies → `douyin.com`
3. 复制关键字段：`__ac_nonce`、`__ac_signature`、`s_v_web_id`、`ttwid`、`passport_csrf_token`
4. `cp config/config.example.json config/config.json`（首次使用）
5. 把各字段填入 `config/config.json` 的 `cookie` 对象中（每个字段一个键值对）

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
- aweme_id 从 302 Location 提取，正则 `/(?:video|note)/(\d+)`（**图集/实况图重定向到 `/share/note/{id}`**，只匹配 video 会解析失败）
- 图集元数据在**顶层 `images`**（实测 aweme_type=0）；开源项目假设的 `image_post_info` 字段本次未出现，别依赖
- 图片直链优先级实测：`url_list` 中 `.jpeg/.jpg` 镜像（兼容性最好）→ `url_list[0]`（通常 webp 无水印）→ `download_url_list[0]`（带水印兜底）
- 图集 item 带 `video` 字段 = 实况图（动态图），有独立的 `play_addr` mp4 直链（当前版本不下载）
- **MEDIA 发送要求文件在 `~/.hermes/cache/images/` 目录下**（iLink allowlist）；不要用 `videos/` 目录
- 图片 URL 带签名参数（`lk3s=`/`x-expires=`），带 Referer 直下即可，无需处理签名
- 作者名可能全是不可见字符（如 U+115F Hangul Filler），safe_filename 已过滤，文件名兜底为 `douyin_work`
- 抖音 CDN 防盗链：下载请求必须带 `Referer: https://www.douyin.com/`，否则 403
- **先 curl 验证当前反爬状态再动手**——抖音风控随版本升级，方案可能在数月后失效
- 用户提供 Cookie 时：只需要 ttwid/msToken 等匿名值，**不要向用户索要登录态凭证**（sessionid 等），隐私边界
- 免费站逆向：Next.js 站的 API 端点藏在 JS chunk 里（`fetch("/api/parse")` 之类），但通常有 ticket 校验；反制成本高，别投入太多
- 微信 iLink 视频发送限制未完全实测（6.3MB 能发但用户未确认收到）；>20MB 建议用 ffmpeg 压 720p/crf28
- 同一视频重复下载已自动追加时间戳避免冲突；如仍需强制覆盖，可先手动删旧文件

## Changelog

### v2.4.0 (2026-08-23) — a_bogus 签名 + 登录态翻页

- **a_bogus 签名**：`sign_url` 首选 a_bogus（F2 项目 Apache 2.0 纯 Python + gmssl，无 Node 依赖），失败回退 X-Bogus；文件从 `~/.hermes/scripts/abogus.py` 或 skill scripts/ 加载（**不复制进 public 仓库**）
- **登录态 Cookie 翻页**：实测**翻页关键在登录态 Cookie**（sessionid），签名算法新旧均可；章鱼哥推文（6085 作品）实测翻 32 页拿到 **631 条唯一作品**，逐页新内容无重复
- **config.json 结构**：登录态 Cookie 字段多（65 个），嵌套 dict 直接存 k=v；注意过滤复制时夹带的空 key 垃圾段（`;=douyin.com`）
- **实测记录**：匿名 Cookie + 任意签名 → 仅第一页 18-20 条（翻页返回空/重复）；登录态 + a_bogus/X-Bogus → 翻页畅通
- **已知边界**：第 33 页起返回空列表但 has_more=1（服务端对单会话翻页深度有限制，631 条后中断）

### v2.3.0 (2026-08-22) — 作品列表获取（X-Bogus 签名）

- **新增作品列表**：用户主页链接现在输出最近作品清单（标题/类型/发布时间/点赞/评论/收藏/分享/直链），`get_user_posts` 分页拉取 `aweme/v1/web/aweme/post/`（max_cursor 翻页 + 0.5s 节流）
- **X-Bogus 签名**：`sign_url` 用 douyin-tiktok-scraper 库内置 X-Bogus.js 生成签名（execjs+Node 编译，惰性初始化缓存复用）；**JS 不复制进 git 仓库**（public），运行时从 site-packages 读取，未装库时给清晰提示
- **实测**：`aweme/post` 无签名返回 200 空响应 / H5 老接口 shark_fail(11110)；签名后 status_code=0 正常返回
- **容错**：作品列表失败（如签名失效）不影响主页信息输出，仅打印 ⚠️
- **新依赖**：`douyin-tiktok-scraper`（含 X-Bogus.js）+ Node.js 运行时（execjs 依赖）

### v2.2.0 (2026-08-22) — 用户主页信息获取

- **新增用户主页支持**：`extract_url` 匹配 `/share/user/` 链接；`detect_link_type` 区分 user/work（短链先解析重定向目标再判断）
- **新增 API**：`extract_sec_uid`（从重定向 Location 提取 sec_uid，支持 `/user/{sec_uid}` 与 `sec_uid=` 参数兜底）；`get_user_profile` 调 `/aweme/v1/web/user/profile/other/`（aid=6383 + Cookie，实测可通）
- **输出**：`print_user_profile` 打印昵称/抖音号/UID/签名/性别/IP属地/企业认证/作品数/获赞/关注/粉丝/头像直链；用户主页**只输出文本信息，不下载文件**
- **实测**：短链 `v.douyin.com` 重定向到 `/share/user/` 走用户流程；视频/图集流程回归通过（候选镜像 403 自动切换）

### v2.1.0 (2026-08-20) — 实况图动态视频下载（方案 A）

- **实况视频下载**：`extract_image_urls()` 新增 `live_url` 字段——从 item.video 提取无水印动态视频直链（`play_addr_h264` > `play_addr` > `play_addr_lowbr`；实测 `download_addr` 是带水印版，勿用）
- **main() 双文件输出**：实况图作品同时下载静态图（`{名}_{N}.jpg`）+ 动态视频（`{名}_live_{N}.mp4`），分别输出 DOWNLOAD_PATH
- **LSP 修复**：`extract_image_urls` 中 video 条件表达式改显式 isinstance 判断，消除 Pyright reportOptionalMemberAccess 告警
- **实测验证**：静态图 161KB jpeg + 实况视频 193KB mp4（`file` 确认 ISO Media/MP4 有效）；视频链路回归通过

### v2.0.0 (2026-08-20) — 支持图集/实况图（跨大版本）

- **新增图片支持**：`detect_media_type()` 判定视频/图集（顶层 `images` 字段，实测 aweme_type=0 不可靠）；`extract_image_urls()` 提取每张图直链（优先级 jpeg 镜像 → url_list[0] → download_url_list 兜底）；`infer_image_ext()` 从 CDN URL 推断扩展名
- **链接解析兼容 note**：短链重定向正则 `/(?:video|note)/(\d+)`，支持图集/实况图作品的 `/share/note/{id}` 路径；`extract_url` 新增 `/note/\d+` 长链格式
- **下载校验参数化**：`download_video` 新增 `expect_mp4` 参数（图片跳过 ftyp 校验）+ `min_size` 图片档 10KB
- **文件名加固**：safe_filename 新增 suffix/index/live 参数；过滤不可见字符（U+115F 等），作者/标题为空时兜底 `douyin_work`
- **多文件输出**：图集逐张下载，每张输出一个 `DOWNLOAD_PATH:` 行
- **实况图识别**：item 带 `video` 字段标记为实况图（动态图），v2.0.0 仅下载静态图并提示
- **开源方案调研**（jiji262/douyin-downloader 9.4k⭐、JoeanAmier/TikTokDownloader 15.4k⭐、putyy/res-downloader 19.3k⭐）：实测发现开源假设的 `image_post_info`/`aweme_type∈{2,68,150}` 字段与真实 API 不符，以实测为准

### v1.4.1 (2026-08-20) — 移除向后兼容

- **删除 cookie.txt / cookie.template.txt**：未发布过无旧用户，不留兼容包袱；模板统一用 config/config.example.json（占位值入库）
- **load_config 惰性加载**：改为用到才读配置（缓存复用），`--help` 不再因缺配置失败；配置缺失时报错提示复制 example 模板
- **.gitignore 精简**：仅排除 config/config.json（真实凭据）与 *.bak

### v1.4.0 (2026-08-20) — 配置迁移 + 重试/下载校验精细化

- **配置迁移**：平铺 cookie.txt → `config/config.json` 嵌套结构（cookie 对象 + output_dir），标准库 json 解析零依赖
- **P1 重试精细化**：`retry_async` 新增 `retryable` 谓词；`is_retryable_http` 只对 5xx/网络异常重试，4xx 立即失败（重试无意义且加重风控）；`get_aweme_id` 缺失重试已补齐
- **API 报错分类**：419 Cookie 过期 / 403 风控 / 401 未授权 / 404 已删除，各自明确提示
- **P2 下载校验加严**：响应头 Content-Length 预校验 + 实际大小 vs Content-Length 对比（防断流）+ 100KB 最小大小阈值（min_size 可调，gif/webp 豁免）
- **安全**：新增 .gitignore 排除 config.json/*.bak，凭据绝不入库

### v1.3.0 (2026-08-19) — 代码健壮性修复

- **P1-1** HTTP 状态码检查：`get_video_info` 先查 `resp.status`，非 200 给出明确报错
- **P1-2** 全流程重试：`get_video_info` 和 `download_video` 加指数退避重试（最多 2 次）
- **P1-3** 下载内容校验：检查文件大小 > 0 + MP4 文件头（ftyp box），无效文件自动删除
- **P1-4** 文件名冲突：已存在文件自动追加时间戳，避免 iLink 去重问题
- **P1-5** Cookie 前置校验：调 API 前检查空 Cookie，提前提示用户更新
- **P2-6** 修正 Python 版本声明：3.8+ → 3.10+
- **P2-7** 修正 docstring：删除"requests"（实际只依赖 aiohttp）
- **P2-8** 重定向放宽：条件改为 3xx（含 301/303）
- **P2-9** bit_rate 取最高码率：备用分支按 `bit_rate` 字段取最大值的 item（不再取第一条）
- **P2-10** 复用 ClientSession：`main()` 中创建一次，传入各函数
- **P2-12** 新增 `config/cookie.template.txt` 占位模板

### v1.2.0 (2026-08-19) — 合并 media 版知识

- 合并 `media/douyin-video-download` 独有知识入 SKILL.md
- 新增：核心原理 4 条、2026-08 反爬实测现状表、Pitfalls 10 条、ttwid 自动获取说明
- 迁移 references 文件到顶层
- 删除废弃 media skill

### v1.1.0 — 初始版本

- 单文件 async 全流程：解析短链 → 调 API → 选链 → 下载
- 支持短链/长链/iesdouyin 多种链接格式
- 流式写盘，2GB 内存友好

## 已知限制

- Cookie 有效期不定（数周至数月），失效后需重新从浏览器复制
- 当前仅支持公开作品，不支持私密/关注可见作品
- 平台适配依赖：发送文件需复制到对应平台的 allowlist 目录（如 Hermes 微信 iLink 需 `~/.hermes/cache/images/`）
- 微信 iLink 视频大小限制未完全明确，超 20MB 建议压缩
- 图集多图下载时逐张串行，单张失败不影响其他（输出 ⚠️ 提示）

## 待办 (TODO)

- [ ] **ffprobe 解码校验**：目前下载校验靠 Content-Length 对比 + ftyp 文件头 + 最小大小阈值。CDN 若返回带合法 ftyp 头的占位假视频（几 KB 打不开的死视频），现有校验无法识别。最严做法是下载后调 `ffprobe`（`ffprobe -v error -show_entries format=duration -of csv`）验证真能解码。代价：引入外部二进制依赖，且每次下载多一次子进程调用。等有需求场景再实现。