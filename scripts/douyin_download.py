#!/usr/bin/env python3
"""
抖音无水印视频解析 & 下载 (Hermes Skill)
不依赖 douyin-tiktok-scraper 库，只依赖 requests + aiohttp
用法：python3 douyin_download.py <链接或文本>
"""
import asyncio, json, os, re, sys, html
import aiohttp

# ====== 配置 ======
# 下载目录：优先级 命令行 --output > 环境变量 DOUYIN_OUTPUT_DIR > 默认 ./downloads
DEFAULT_CACHE = os.path.join(os.getcwd(), "downloads")

# 从 config/cookie.txt 读取 Cookie
COOKIE_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "cookie.txt")
if os.path.exists(COOKIE_FILE):
    with open(COOKIE_FILE) as f:
        DOUYIN_COOKIE = f.read().strip()
else:
    DOUYIN_COOKIE = ""

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"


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


async def get_aweme_id(url: str) -> str:
    """短链重定向，提取 aweme_id"""
    async with aiohttp.ClientSession() as s:
        async with s.get(url, headers={"User-Agent": UA}, allow_redirects=False, timeout=10) as resp:
            if resp.status == 302:
                location = resp.headers.get("Location", "")
            else:
                # 直接访问
                async with s.get(url, headers={"User-Agent": UA}, timeout=10) as r2:
                    location = str(r2.url)
    m = re.search(r'/video/(\d+)', location)
    if m:
        return m.group(1)
    raise ValueError(f"无法提取 aweme_id，location: {location}")


async def get_video_info(aweme_id: str) -> dict:
    """调抖音 API 获取视频元数据"""
    api_url = f"https://www.douyin.com/aweme/v1/web/aweme/detail/?device_platform=webapp&aid=6383&aweme_id={aweme_id}"
    headers = {
        "User-Agent": UA,
        "Referer": "https://www.douyin.com/",
        "Cookie": DOUYIN_COOKIE,
    }
    async with aiohttp.ClientSession() as s:
        async with s.get(api_url, headers=headers, timeout=15) as resp:
            raw = await resp.text()
            data = json.loads(raw)
    detail = data.get("aweme_detail")
    if not detail:
        raise ValueError(f"API 返回空数据: {json.dumps(data, ensure_ascii=False)[:200]}")
    return detail


def extract_play_url(detail: dict) -> str:
    """从元数据中提取无水印直链"""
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
                for item in addr:
                    ul = item.get("play_addr", {}).get("url_list", [])
                    if ul:
                        url_list = ul
                        break
    if not url_list:
        raise ValueError("未找到任何视频直链")
    return url_list[0].replace("http://", "https://")


async def download_video(url: str, path: str) -> int:
    """下载视频，加 Referer 防盗链"""
    headers = {
        "User-Agent": UA,
        "Referer": "https://www.douyin.com/",
    }
    async with aiohttp.ClientSession() as s:
        async with s.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=180)) as resp:
            if resp.status != 200:
                raise Exception(f"下载失败 HTTP {resp.status}")
            with open(path, "wb") as f:
                while True:
                    chunk = await resp.content.read(8192)
                    if not chunk:
                        break
                    f.write(chunk)
            return os.path.getsize(path)


async def main():
    import argparse

    parser = argparse.ArgumentParser(description="抖音无水印视频解析下载")
    parser.add_argument("text", nargs="?", help="抖音链接或含链接的文本")
    parser.add_argument("--output", "-o", help="下载目录（默认环境变量 DOUYIN_OUTPUT_DIR 或 ./downloads）")
    args = parser.parse_args()

    raw = args.text or ""
    if not raw:
        raw = sys.stdin.read().strip() if not sys.stdin.isatty() else ""

    # 确定下载目录
    cache_dir = (
        args.output
        or os.environ.get("DOUYIN_OUTPUT_DIR")
        or DEFAULT_CACHE
    )
    os.makedirs(cache_dir, exist_ok=True)

    url = extract_url(raw)
    if not url:
        print("❌ 未找到抖音链接")
        sys.exit(1)

    print(f"🔗 解析链接: {url}", flush=True)

    try:
        aweme_id = await get_aweme_id(url)
        print(f"📌 视频ID: {aweme_id}", flush=True)

        detail = await get_video_info(aweme_id)
        author = detail.get("author", {}).get("nickname", "unknown")
        desc = detail.get("desc", "")[:50]
        print(f"👤 作者: {author}", flush=True)
        print(f"📝 标题: {desc}", flush=True)

        video_url = extract_play_url(detail)
        print(f"📹 无水印直链: {video_url[:120]}...", flush=True)

        # 下载
        safe_name = re.sub(r'[^\w\u4e00-\u9fff-]', '_', f"{author}_{desc}")[:60]
        filename = f"{safe_name}.mp4"
        path = os.path.join(cache_dir, filename)

        print("⬇️ 正在下载...", flush=True)
        size = await download_video(video_url, path)
        size_mb = size / 1024 / 1024
        print(f"✅ 下载完成: {path} ({size_mb:.1f} MB)", flush=True)

        # 输出文件路径（调用者负责复制到平台 allowlist 目录后再发送）
        print(f"\nDOWNLOAD_PATH:{path}", flush=True)

    except Exception as e:
        print(f"❌ 失败: {e}", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())