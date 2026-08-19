# douyin_download.py 代码审查记录 (2026-08-19)

审查对象: `~/.hermes/skills/douyin-download/scripts/douyin_download.py`
（已部署 skill v1.1.0，175 行，仅依赖 aiohttp。注意：与 media skill 自己的 scripts/douyin_download.py 是**不同版本**——部署版用 config/cookie.txt 读 Cookie，media 版把 Cookie 写死在脚本变量里，本审查只针对部署版。）

结论: 结构清晰、async 单文件全流程（提取→重定向→API→选链→流式下载）合格，安全面干净（无 subprocess/eval，文件名已 sanitize）。短板在**健壮性和文档一致性**。审查后已给用户修复选项（clarify），用户未确认，代码未改动。

## P1 健壮性（建议修，每条 <10 行改动）

1. **get_video_info 不检查 HTTP 状态码**（L63-66）直接 `json.loads(resp.text())`：
   - 403/5xx → 抛难懂的 JSONDecodeError
   - 200 但验证页/风控页 → 报 "API 返回空数据"，信息不足
   修：先查 `resp.status`，非 200 给带状态码的明确报错。

2. **全流程零重试**：抖音 API 有 429 限流（商汤之外，抖音侧也实测过 429）和偶发 5xx。加 1~2 次指数退避重试是性价比最高的改进。

3. **下载不校验内容有效性**（L98-114）：只查 status==200，CDN 若返回 200 的 HTML 错误页会把垃圾存成 .mp4。修：校验文件 >0 字节 + MP4 文件头（ftyp box）或 Content-Type。

4. **文件名确定性冲突**（L158-160）：文件名 = `{author}_{desc}`，同视频重复下载必然同名 → ① 覆盖旧文件；② 与微信 iLink 同名去重冲突（记忆：必须换新文件名才能重发）。修：文件已存在时追加时间戳/序号。

5. **Cookie 缺失/为空不提前报错**（L16-20, 61）：cookie.txt 不存在也照样发 `Cookie: ""` 白跑一次。修：调 API 前校验非空，提示"cookie 缺失，更新 config/cookie.txt"。

## P2 一致性/细节

6. skill 目录残留 `__pycache__/douyin_download.cpython-311.pyc`（py311 编译，与当前 py3.12 不符）——删除。
7. SKILL.md 依赖表写 "Python 3.8+"，但代码 L25 用 PEP 604 `str | None`（需 **3.10+**）。改声明或改语法。
8. docstring L4 写"只依赖 requests + aiohttp"，实际只 import 了 aiohttp。
9. get_aweme_id 只显式处理 302；301/303 会走兜底二次请求（且兜底请求未带 Referer）。可放宽条件为 3xx 且有 Location。
10. extract_play_url 走 bit_rate 备用分支时取第一条（可能最低码率）→ 取 max。
11. 每步新建一个 ClientSession（共 3 个）→ 可复用同一 session。

## 已确认没问题的部分

- extract_url 正则覆盖 v.douyin.com 短码（含连字符 `[\w-]+`）、/video/、iesdouyin 三种格式
- 超时设置合理（10s/15s/180s）；流式 chunk 写盘不占内存（2GB VPS 友好）
- 异常统一 exit 1 + 中文提示，适合被 agent 命令行调用
- 短链 302 优先 + 否则跟随重定向取 r2.url 的兜底逻辑正确

## 修复状态

用户未确认（clarify 超时），代码零改动。下次用户明确同意后再动手，从 P1 的 1/2/4 开始（重试+状态检查+文件名去重）。