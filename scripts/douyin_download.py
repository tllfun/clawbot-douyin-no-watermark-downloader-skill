#!/usr/bin/env python3
"""
抖音无水印视频解析 & 下载 (Hermes Skill)
不依赖 douyin-tiktok-scraper 库，只依赖 aiohttp
用法：python3 douyin_download.py <链接或文本>
"""
import asyncio, json, os, re, sys, html, time
import aiohttp

# ====== 配置 ======
# 下载目录：优先级 命令行 --output > 环境变量 DOUYIN_OUTPUT_DIR > config.json > 默认 ./downloads
DEFAULT_CACHE = os.path.join(os.getcwd(), "downloads")

CONFIG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
_CONFIG_CACHE: dict | None = None


def load_config() -> dict:
    """读取 config/config.json（不存在时给出复制模板的提示）；结果缓存复用"""
    global _CONFIG_CACHE
    if _CONFIG_CACHE is not None:
        return _CONFIG_CACHE
    if not os.path.exists(CONFIG_FILE):
        raise FileNotFoundError(
            "缺少 config/config.json — 请复制 config/config.example.json 为 config/config.json "
            "并填入你的抖音 Cookie（douyin.com F12 → Application → Cookies）"
        )
    with open(CONFIG_FILE) as f:
        cfg = json.load(f)
    cookie_obj = cfg.get("cookie")
    if isinstance(cookie_obj, dict):  # 嵌套结构 {字段: 值}
        cookie_str = "; ".join(f"{k}={v}" for k, v in cookie_obj.items())
    else:  # 兼容平铺字符串
        cookie_str = str(cookie_obj)
    _CONFIG_CACHE = {"cookie": cookie_str, "output_dir": cfg.get("output_dir")}
    return _CONFIG_CACHE

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"


async def retry_async(fn, max_retries=2, base_delay=1, retryable=None, ctx=""):
    """指数退避重试函数

    retryable: 可选谓词函数, 接收异常返回 True=可重试 / False=直接抛出
    """
    last_exc = Exception("retry_async 未执行任何尝试")  # fallback
    for attempt in range(max_retries + 1):
        try:
            return await fn()
        except Exception as e:
            last_exc = e
            # 判定是否值得重试: 未指定谓词时默认全部重试
            if retryable is not None and not retryable(e):
                raise
            if attempt < max_retries:
                delay = base_delay * (2 ** attempt)
                print(f"⚠️ 重试 ({attempt+1}/{max_retries}){ctx}: {e} 等待 {delay}s...", flush=True)
                await asyncio.sleep(delay)
    raise last_exc


def is_retryable_http(e: Exception) -> bool:
    """HTTP 类错误是否值得重试: 5xx/网络异常重试, 4xx 直接失败"""
    msg = str(e)
    # 网络层异常 (aiohttp.ClientError / timeout) 可重试
    if isinstance(e, (aiohttp.ClientError, asyncio.TimeoutError)):
        return True
    # 显式 HTTP 状态码: 只重试 5xx
    import re as _re
    m = _re.search(r"HTTP (\d{3})", msg)
    if m:
        return int(m.group(1)) >= 500
    # 其他业务异常不重试, 直接上抛
    return False


def extract_url(text: str) -> str | None:
    """从文本中提取抖音链接"""
    for p in [
        r'https?://v\.douyin\.com/[\w-]+',
        r'https?://www\.douyin\.com/video/\d+',
        r'https?://www\.iesdouyin\.com/share/video/\d+',
        r'https?://www\.douyin\.com/share/video/\d+',
    ]:
        m = re.search(p, text)
        if m:
            return m.group(0)
    return None


async def get_aweme_id(url: str, s: aiohttp.ClientSession) -> str:
    """短链重定向，提取 aweme_id"""
    async with s.get(url, headers={"User-Agent": UA}, allow_redirects=False, timeout=10) as resp:
        if 300 <= resp.status < 400 and "Location" in resp.headers:
            location = resp.headers["Location"]
        else:
            # 兜底：跟随重定向获取最终 URL
            async with s.get(url, headers={"User-Agent": UA}, timeout=10) as r2:
                location = str(r2.url)
    m = re.search(r'/video/(\d+)', location)
    if m:
        return m.group(1)
    raise ValueError(f"无法提取 aweme_id，location: {location}")


async def get_video_info(aweme_id: str, s: aiohttp.ClientSession) -> dict:
    """调抖音 API 获取视频元数据"""
    cfg = load_config()
    if not cfg["cookie"]:
        raise ValueError(
            "Cookie 缺失 — 请复制 config/config.example.json 为 config/config.json "
            "并从浏览器 (douyin.com F12 → Application → Cookies) 填入各字段"
        )

    api_url = f"https://www.douyin.com/aweme/v1/web/aweme/detail/?device_platform=webapp&aid=6383&aweme_id={aweme_id}"
    headers = {
        "User-Agent": UA,
        "Referer": "https://www.douyin.com/",
        "Cookie": load_config()["cookie"],
    }
    async with s.get(api_url, headers=headers, timeout=15) as resp:
        if resp.status != 200:
            hints = {
                419: "Cookie 已过期 — 打开浏览器重新访问 douyin.com 复制新 Cookie 到 config/config.json",
                403: "触发风控 — 检查 Cookie 是否完整，或稍后再试",
                401: "未授权 — Cookie 字段缺失或无效",
                404: "视频不存在或已删除",
            }
            hint = hints.get(resp.status, "")
            raise ValueError(f"抖音 API 返回 HTTP {resp.status}（期望 200）{hint}".strip())
        raw = await resp.text()
        data = json.loads(raw)
    detail = data.get("aweme_detail")
    if not detail:
        raise ValueError(f"API 返回空数据: {json.dumps(data, ensure_ascii=False)[:200]}")
    return detail


def extract_play_url(detail: dict) -> str:
    """从元数据中提取无水印直链（取最高码率）"""
    video = detail.get("video", {})
    play_addr = video.get("play_addr", {})
    url_list = play_addr.get("url_list", [])
    if not url_list:
        # 备用：尝试其他视频地址
        for key in ("play_addr_lowbr", "bit_rate", "download_addr"):
            addr = video.get(key, {})
            if isinstance(addr, dict):
                ul = addr.get("url_list", [])
                if ul:
                    url_list = ul
                    break
            elif isinstance(addr, list):
                # bit_rate 数组：选码率最高的 item（每个 item 有 bit_rate 数字字段）
                items = [
                    it for it in addr
                    if isinstance(it, dict) and it.get("play_addr", {}).get("url_list")
                ]
                if items:
                    best = max(items, key=lambda it: it.get("bit_rate", 0) or 0)
                    url_list = best["play_addr"]["url_list"]
                    break
    if not url_list:
        raise ValueError("未找到任何视频直链")
    # url_list 为同一文件的 CDN 镜像（码率相同），任取一条
    return url_list[0].replace("http://", "https://")


async def download_video(url: str, path: str, s: aiohttp.ClientSession, min_size: int = 100 * 1024) -> int:
    """下载视频，加 Referer 防盗链；校验响应头 Content-Length 与最小大小

    min_size: 最小可接受字节数(默认 100KB)。抖音视频通常 >100KB，
              CDN 反爬返回的错误页/占位文件远小于此，可提前识别。
    """
    headers = {
        "User-Agent": UA,
        "Referer": "https://www.douyin.com/",
    }
    async with s.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=180)) as resp:
        if resp.status != 200:
            raise Exception(f"下载失败 HTTP {resp.status}")
        # 预校验: 响应头声明的大小
        content_length = resp.content_length  # 可能为 None(分块传输)
        if content_length is not None and content_length < min_size:
            raise Exception(f"下载文件过小 ({content_length} 字节 < {min_size})，CDN 可能返回了错误页")
        with open(path, "wb") as f:
            while True:
                chunk = await resp.content.read(8192)
                if not chunk:
                    break
                f.write(chunk)
        size = os.path.getsize(path)
        if size == 0:
            os.remove(path)
            raise Exception("下载文件为空，已删除")
        # 校验实际大小 >= 最小阈值（防 CDN 返回短内容）
        if size < min_size and not (path.endswith(".gif") or path.endswith(".webp")):
            os.remove(path)
            raise Exception(f"下载文件过小 ({size} 字节)，疑似错误页，已删除")
        # 实际下载量与响应头声明量对比（防中途断流）
        if content_length is not None and size < content_length:
            os.remove(path)
            raise Exception(f"下载不完整 ({size}/{content_length} 字节)，已删除")
        # 验证 MP4 文件头（ftyp box 位于字节 4-7）
        with open(path, "rb") as f:
            header = f.read(8)
        if len(header) >= 8 and header[4:8] != b"ftyp" and not (path.endswith(".gif") or path.endswith(".webp")):
            os.remove(path)
            raise Exception("下载文件非有效视频（文件头非 MP4），CDN 可能返回了错误页面")
        return size


def safe_filename(author: str, desc: str, cache_dir: str) -> str:
    """生成安全的文件名，冲突时自动追加时间戳"""
    safe = re.sub(r'[^\w\u4e00-\u9fff-]', '_', f"{author}_{desc}")[:60]
    filename = f"{safe}.mp4"
    path = os.path.join(cache_dir, filename)
    if os.path.exists(path):
        timestamp = int(time.time())
        filename = f"{safe}_{timestamp}.mp4"
        path = os.path.join(cache_dir, filename)
    return path


async def main():
    import argparse

    parser = argparse.ArgumentParser(description="抖音无水印视频解析下载")
    parser.add_argument("text", nargs="?", help="抖音链接或含链接的文本")
    parser.add_argument("--output", "-o", help="下载目录（默认环境变量 DOUYIN_OUTPUT_DIR 或 ./downloads）")
    args = parser.parse_args()

    raw = args.text or ""
    if not raw:
        raw = sys.stdin.read().strip() if not sys.stdin.isatty() else ""

    # 确定下载目录：命令行 > 环境变量 > config.json > 默认
    # 配置缺失时(FileNotFoundError)跳过, 留给后续 API 调用处报友好提示
    try:
        cfg_output_dir = load_config()["output_dir"]
    except FileNotFoundError:
        cfg_output_dir = None
    cache_dir = (
        args.output
        or os.environ.get("DOUYIN_OUTPUT_DIR")
        or cfg_output_dir
        or DEFAULT_CACHE
    )
    os.makedirs(cache_dir, exist_ok=True)

    url = extract_url(raw)
    if not url:
        print("❌ 未找到抖音链接")
        sys.exit(1)

    print(f"🔗 解析链接: {url}", flush=True)

    try:
        async with aiohttp.ClientSession() as s:
            async def _get_id():
                return await get_aweme_id(url, s)
            aweme_id = await retry_async(_get_id, retryable=is_retryable_http, ctx=" [短链解析]")
            print(f"📌 视频ID: {aweme_id}", flush=True)

            async def _fetch_info():
                return await get_video_info(aweme_id, s)
            detail = await retry_async(_fetch_info, retryable=is_retryable_http, ctx=" [API]")
            author = detail.get("author", {}).get("nickname", "unknown")
            desc = detail.get("desc", "")[:50]
            print(f"👤 作者: {author}", flush=True)
            print(f"📝 标题: {desc}", flush=True)

            video_url = extract_play_url(detail)
            print(f"📹 无水印直链: {video_url[:120]}...", flush=True)

            # 生成安全文件名（冲突自动加时间戳）
            path = safe_filename(author, desc, cache_dir)

            async def _download():
                return await download_video(video_url, path, s)
            print("⬇️ 正在下载...", flush=True)
            size = await retry_async(_download, retryable=is_retryable_http, ctx=" [下载]")
            size_mb = size / 1024 / 1024
            print(f"✅ 下载完成: {path} ({size_mb:.1f} MB)", flush=True)

            # 输出文件路径（调用者负责复制到平台 allowlist 目录后再发送）
            print(f"\nDOWNLOAD_PATH:{path}", flush=True)

    except Exception as e:
        print(f"❌ 失败: {e}", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())