#!/usr/bin/env python3
"""
抖音无水印视频解析 & 下载 (Hermes Skill)
不依赖 douyin-tiktok-scraper 库，只依赖 aiohttp
用法：python3 douyin_download.py <链接或文本>
"""
import asyncio, json, os, re, sys, html, time, urllib.parse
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
    """从文本中提取抖音链接（支持作品链接与用户主页链接）"""
    for p in [
        r'https?://v\.douyin\.com/[\w-]+',
        r'https?://www\.douyin\.com/(?:video|note)/\d+',
        r'https?://www\.iesdouyin\.com/share/(?:video|note|user)/\w+',
        r'https?://www\.douyin\.com/share/(?:video|note|user)/\w+',
    ]:
        m = re.search(p, text)
        if m:
            return m.group(0)
    return None


def detect_link_type(url: str) -> str:
    """判断链接类型: 'user'（用户主页）或 'work'（视频/图集作品）"""
    # 用户主页：路径含 /user/ 或重定向目标含 sec_uid
    if re.search(r'/user/\w+', url):
        return 'user'
    return 'work'


async def get_aweme_id(url: str, s: aiohttp.ClientSession) -> str:
    """短链重定向，提取 aweme_id（视频 /video/ 与图集 /note/ 均支持）"""
    async with s.get(url, headers={"User-Agent": UA}, allow_redirects=False, timeout=10) as resp:
        if 300 <= resp.status < 400 and "Location" in resp.headers:
            location = resp.headers["Location"]
        else:
            # 兜底：跟随重定向获取最终 URL
            async with s.get(url, headers={"User-Agent": UA}, timeout=10) as r2:
                location = str(r2.url)
    m = re.search(r'/(?:video|note|slides)/(\d+)', location)
    if m:
        return m.group(1)
    raise ValueError(f"无法提取 aweme_id，location: {location}")


async def extract_sec_uid(url: str, s: aiohttp.ClientSession) -> str:
    """从用户主页分享链接提取 sec_uid（短链重定向后从 /user/{sec_uid} 提取）"""
    async with s.get(url, headers={"User-Agent": UA}, allow_redirects=False, timeout=10) as resp:
        if 300 <= resp.status < 400 and "Location" in resp.headers:
            location = resp.headers["Location"]
        else:
            async with s.get(url, headers={"User-Agent": UA}, timeout=10) as r2:
                location = str(r2.url)
    # 从 /share/user/{sec_uid} 或 URL 参数 sec_uid=... 提取
    m = re.search(r'/user/(\w[\w.-]+)', location)
    if m:
        return m.group(1)
    m = re.search(r'sec_uid=([^&]+)', location)
    if m:
        return m.group(1)
    raise ValueError(f"无法提取 sec_uid，location: {location}")


async def get_user_profile(sec_uid: str, s: aiohttp.ClientSession) -> dict:
    """调抖音 API 获取用户主页信息"""
    cfg = load_config()
    if not cfg["cookie"]:
        raise ValueError("Cookie 缺失 — 请检查 config/config.json")

    api_url = f"https://www.douyin.com/aweme/v1/web/user/profile/other/?device_platform=webapp&aid=6383&sec_user_id={sec_uid}"
    headers = {
        "User-Agent": UA,
        "Referer": "https://www.douyin.com/",
        "Cookie": load_config()["cookie"],
    }
    async with s.get(api_url, headers=headers, timeout=15) as resp:
        if resp.status != 200:
            hints = {
                419: "Cookie 已过期",
                403: "触发风控",
                404: "用户不存在或已注销",
            }
            hint = hints.get(resp.status, "")
            raise ValueError(f"抖音用户 API 返回 HTTP {resp.status}（期望 200）{hint}".strip())
        raw = await resp.text()
        data = json.loads(raw)
    user = data.get("user")
    if not user:
        raise ValueError(f"用户 API 返回空数据: {json.dumps(data, ensure_ascii=False)[:200]}")
    return user


# ====== a_bogus / X-Bogus 签名（作品列表 API 需要，惰性初始化） ======
# a_bogus: 2024+ 抖音 web 端签名（F2 项目 Apache 2.0，纯 Python + gmssl，无 Node 依赖）
#   文件来源: ~/.hermes/scripts/abogus.py 或 skill scripts/ 下的 abogus.py（不复制进 public 仓库）
# X-Bogus: 2023 旧算法（douyin-tiktok-scraper 库内置 X-Bogus.js，需 execjs + Node）
# 实测 (2026-08): 翻页关键在**登录态 Cookie**（sessionid），两者在登录态下均能翻页
_ABOGUS_MOD = None
_ABOGUS_ERROR = None
_XBOGUS_CTX = None
_XBOGUS_ERROR = None


def _load_abogus():
    """惰性加载 a_bogus 纯 Python 实现（优先级: 脚本同目录 > ~/.hermes/scripts）"""
    global _ABOGUS_MOD, _ABOGUS_ERROR
    if _ABOGUS_MOD is not None or _ABOGUS_ERROR is not None:
        if _ABOGUS_ERROR:
            raise _ABOGUS_ERROR
        return _ABOGUS_MOD
    import importlib.util as _ilu
    candidates = [
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "abogus.py"),
        os.path.expanduser("~/.hermes/scripts/abogus.py"),
    ]
    mod_path = next((p for p in candidates if os.path.exists(p)), None)
    if not mod_path:
        _ABOGUS_ERROR = ImportError(
            "缺少 abogus.py（a_bogus 签名）：请从 F2 项目 https://github.com/Johnserf-Seed/f2 的 "
            "f2/utils/abogus.py 复制到 ~/.hermes/scripts/abogus.py（Apache 2.0 许可证）"
        )
        raise _ABOGUS_ERROR
    try:
        _spec = _ilu.spec_from_file_location("abogus_sig", mod_path)
        _ABOGUS_MOD = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_ABOGUS_MOD)
    except Exception as e:
        _ABOGUS_ERROR = RuntimeError(f"abogus.py 加载失败: {e}")
        raise _ABOGUS_ERROR
    return _ABOGUS_MOD


def _get_xbogus_ctx():
    """惰性编译 X-Bogus.js（execjs 编译约 1s，缓存复用；fallback 用）"""
    global _XBOGUS_CTX, _XBOGUS_ERROR
    if _XBOGUS_CTX is not None or _XBOGUS_ERROR is not None:
        if _XBOGUS_ERROR:
            raise _XBOGUS_ERROR
        return _XBOGUS_CTX
    import execjs
    # 查找 X-Bogus.js：优先 site-packages 中的 douyin_tiktok_scraper，其次 skill scripts 目录
    candidates = []
    try:
        import douyin_tiktok_scraper as _dts
        candidates.append(os.path.join(os.path.dirname(_dts.__file__), "X-Bogus.js"))
    except ImportError:
        pass
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "X-Bogus.js"))
    js_path = next((p for p in candidates if os.path.exists(p)), None)
    if not js_path:
        _XBOGUS_ERROR = ImportError(
            "缺少 X-Bogus.js：请先 pip install douyin-tiktok-scraper "
            "（或把 X-Bogus.js 放到 scripts/ 目录）"
        )
        raise _XBOGUS_ERROR
    try:
        _XBOGUS_CTX = execjs.compile(open(js_path).read())
    except Exception as e:
        _XBOGUS_ERROR = RuntimeError(f"X-Bogus.js 编译失败（需 Node.js 运行时）: {e}")
        raise _XBOGUS_ERROR
    return _XBOGUS_CTX


def sign_url(url: str) -> str:
    """给 API URL 追加签名参数（作品列表/列表类 API 需要）

    首选 a_bogus（2024+ 新算法，纯 Python），失败回退 X-Bogus（2023 旧算法）。
    实测翻页关键在登录态 Cookie，签名算法两者均可。
    """
    query = urllib.parse.urlparse(url).query
    try:
        ab = _load_abogus().ABogus(user_agent=UA)
        a_bogus = ab.generate_abogus(query)[1]
        return url + "&a_bogus=" + a_bogus
    except Exception as e:
        print(f"⚠️ a_bogus 签名失败({e})，回退 X-Bogus", file=sys.stderr)
        xbogus = _get_xbogus_ctx().call("sign", query, UA)
        return url + "&X-Bogus=" + xbogus


async def get_user_posts(sec_uid: str, s: aiohttp.ClientSession, max_pages: int = 50, count: int = 20) -> list[dict]:
    """获取用户全部作品列表（分页拉取），返回 aweme_list

    - 需要 X-Bogus 签名（2026-08 实测无签名返回空/11110 shark_fail）
    - max_pages 防死循环上限；has_more=0 或拉到空列表即停
    """
    headers = {
        "User-Agent": UA,
        "Referer": "https://www.douyin.com/",
        "Cookie": load_config()["cookie"],
        "accept-encoding": "gzip, deflate, br",
    }
    all_posts: list[dict] = []
    max_cursor = 0
    for page in range(max_pages):
        api_url = (
            f"https://www.douyin.com/aweme/v1/web/aweme/post/?device_platform=webapp&aid=6383"
            f"&sec_user_id={sec_uid}&count={count}&max_cursor={max_cursor}"
            f"&locate_query=false&publish_video_strategy_type=2"
        )
        try:
            async with s.get(sign_url(api_url), headers=headers, timeout=15) as resp:
                if resp.status != 200:
                    raise ValueError(f"作品列表 API 返回 HTTP {resp.status}")
                raw = await resp.text()
                if not raw.strip():
                    raise ValueError("作品列表 API 返回空响应（签名可能已失效，需更新 X-Bogus.js）")
                data = json.loads(raw)
        except Exception as e:
            # 分页中途失败：保留已拉取的部分，提示中断位置
            if all_posts:
                raise ValueError(f"{e}（已获取 {len(all_posts)} 条后中断）")
            raise
        posts = data.get("aweme_list") or []
        all_posts.extend(posts)
        if not data.get("has_more") or not posts:
            break
        max_cursor = data.get("max_cursor") or 0
        await asyncio.sleep(0.5)  # 分页节流，避免触发风控
    return all_posts


def print_user_posts(posts: list[dict], max_print: int = 20):
    """格式化输出作品列表（仅打印前 max_print 条摘要，完整清单由 export_posts_csv 导出）"""
    if not posts:
        print("\n📭 该用户暂无公开作品")
        return
    total = len(posts)
    shown = min(total, max_print)
    print(f"\n📹 最近作品列表（共 {total} 条，展示前 {shown} 条，按时间倒序）:")
    print("-" * 60)
    import datetime as _dt
    for i, a in enumerate(posts[:max_print], 1):
        aweme_id = a.get("aweme_id", "")
        desc = (a.get("desc") or "(无标题)")[:50].replace("\n", " ")
        ts = a.get("create_time") or 0
        t_str = _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else "未知"
        st = a.get("statistics") or {}
        n_images = len(a.get("images") or [])
        media = f"图集{n_images}张" if n_images else "视频"
        print(f"{i}. [{media}] {desc}")
        print(f"   发布时间: {t_str} | 点赞:{st.get('digg_count', 0)} 评论:{st.get('comment_count', 0)} "
              f"收藏:{st.get('collect_count', 0)} 分享:{st.get('share_count', 0)}")
        print(f"   链接: https://www.douyin.com/video/{aweme_id}")
    if total > shown:
        print(f"...\n（其余 {total - shown} 条见完整清单文件）")


def export_posts_csv(posts: list[dict], author: str, cache_dir: str) -> str:
    """导出作品完整清单为 CSV（utf-8-sig 编码，Excel 直接打开不乱码）

    返回文件路径；空列表时返回 None。
    """
    if not posts:
        return ""
    import csv
    import datetime as _dt
    safe = re.sub(r'[^\u4e00-\u9fffA-Za-z0-9_-]', '_', author)[:30]
    safe = safe.strip("_") or "douyin_user"
    filename = f"{safe}_作品清单_{time.strftime('%Y%m%d_%H%M')}.csv"
    path = os.path.join(cache_dir, filename)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["序号", "标题", "类型", "发布时间", "点赞", "评论", "收藏", "分享", "链接"])
        for i, a in enumerate(posts, 1):
            aweme_id = a.get("aweme_id", "")
            desc = (a.get("desc") or "(无标题)").replace("\n", " ").replace("\r", " ")
            ts = a.get("create_time") or 0
            t_str = _dt.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else "未知"
            st = a.get("statistics") or {}
            n_images = len(a.get("images") or [])
            media = f"图集{n_images}张" if n_images else "视频"
            w.writerow([
                i, desc, media, t_str,
                st.get("digg_count", 0), st.get("comment_count", 0),
                st.get("collect_count", 0), st.get("share_count", 0),
                f"https://www.douyin.com/video/{aweme_id}",
            ])
    return path


def print_user_profile(user: dict):
    """格式化输出用户信息"""
    nickname = user.get("nickname", "unknown")
    unique_id = user.get("unique_id") or user.get("short_id", "")
    uid = user.get("uid", "")
    sec_uid = user.get("sec_uid", "")
    signature = (user.get("signature") or "(无签名)").strip()
    gender_map = {0: "未设置", 1: "男", 2: "女"}
    gender = gender_map.get(user.get("gender", 0), "未知")
    ip_location = user.get("ip_location") or "未知"
    enterprise = user.get("enterprise_verify_reason") or "无"
    avatar = user.get("avatar_larger", {}).get("url_list", [""])[0]

    print(f"👤 昵称: {nickname}")
    print(f"🔖 抖音号: {unique_id}")
    print(f"🆔 UID: {uid}")
    print(f"📝 签名: {signature}")
    print(f"⚧  性别: {gender}")
    print(f"📍 IP属地: {ip_location}")
    print(f"🏢 企业认证: {enterprise}")
    print(f"📹 作品数: {user.get('aweme_count', 0)}")
    print(f"❤️  获赞: {user.get('total_favorited', 0)}")
    print(f"👀 关注: {user.get('following_count', 0)}")
    print(f"👥 粉丝: {user.get('follower_count', 0)}")
    print(f"🖼️ 头像: {avatar}")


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


def detect_media_type(detail: dict) -> str:
    """判定作品类型: 'video'（视频）或 'image'（图集/实况图）

    实测 (2026-08): 图集/实况作品的元数据在**顶层 images 字段**
    （aweme_type=0，不能依赖 aweme_type∈{2,68,150} 的开源假设）。
    """
    images = detail.get("images")
    if isinstance(images, list) and images:
        return "image"
    return "video"


def extract_image_urls(detail: dict) -> list[dict]:
    """提取图集每张图片的无水印直链候选列表 + 实况图动态视频直链

    返回 [{url, candidates, is_live, live_url}]。
    candidates: 有序去重候选列表（下载时逐个尝试，CDN 镜像可能部分失效）。
    实测字段优先级:
      url_list 中 .jpeg/.jpg 镜像（兼容性最好，微信可直接发）
      → url_list 其余镜像（通常 webp 无水印）
      → download_url_list（带水印，兜底）
    is_live=True 表示该 item 带 video 字段（实况图/动态图），
    live_url 为其无水印动态视频直链（video.play_addr_h264/play_addr，
    实测 download_addr 为带水印版，勿用）。
    """
    images = detail.get("images") or []
    result: list[dict] = []
    for item in images:
        if not isinstance(item, dict):
            continue
        candidates: list[str] = []
        url_list = item.get("url_list") or []
        # 1) 优先 .jpeg/.jpg 镜像（同一文件的不同编码，质量相同但兼容性最好）
        for u in url_list:
            if isinstance(u, str) and re.search(r"\.jpe?g(?=[^a-z0-9]|$)", u.lower()):
                candidates.append(u)
        # 2) url_list 其余镜像（webp 无水印）
        for u in url_list:
            if isinstance(u, str) and u not in candidates:
                candidates.append(u)
        # 3) download_url_list（带水印，兜底）
        for u in item.get("download_url_list") or []:
            if isinstance(u, str) and u not in candidates:
                candidates.append(u)
        # 4) 其他兼容字段
        if not candidates:
            for k in ("download_url", "download_addr", "origin_image", "display_image"):
                v = item.get(k)
                if isinstance(v, dict) and v.get("url_list"):
                    candidates.extend(v["url_list"])
                    break
                elif isinstance(v, str):
                    candidates.append(v)
                    break
        if not candidates:
            continue
        candidates = [u.replace("http://", "https://") for u in candidates]
        # 实况图动态视频：play_addr_h264 > play_addr（无水印）；download_addr 是水印版
        live_url: str | None = None
        video = item.get("video")
        if isinstance(video, dict):
            for key in ("play_addr_h264", "play_addr", "play_addr_lowbr"):
                addr = video.get(key)
                if isinstance(addr, dict) and addr.get("url_list"):
                    live_url = addr["url_list"][0]
                    break
        result.append({
            "url": candidates[0],
            "candidates": candidates,
            "is_live": bool(video),
            "live_url": live_url.replace("http://", "https://") if live_url else None,
        })
    return result


def infer_image_ext(url: str) -> str:
    """从 URL 推断图片扩展名（含 CDN 路径中段后缀，如 ...:q75.webp?lk3s=...）"""
    for ext in (".jpeg", ".jpg", ".png", ".webp", ".gif"):
        if re.search(re.escape(ext) + r"(?=[^a-z0-9]|$)", url.lower()):
            return ext
    return ".jpg"


def fix_image_ext(path: str) -> str:
    """按文件头 magic bytes 修正扩展名（候选镜像可能 webp/jpeg 混用，URL 推断不可靠）

    返回修正后的路径；无法识别或扩展名已正确时原样返回。
    """
    with open(path, "rb") as f:
        head = f.read(12)
    ext_map = [
        (b"\xff\xd8\xff", ".jpg"),
        (b"\x89PNG\r\n\x1a\n", ".png"),
        (b"GIF8", ".gif"),
    ]
    real_ext = None
    for magic, ext in ext_map:
        if head.startswith(magic):
            real_ext = ext
            break
    if real_ext is None and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        real_ext = ".webp"
    if not real_ext:
        return path
    cur_ext = os.path.splitext(path)[1].lower()
    if cur_ext == real_ext:
        return path
    new_path = os.path.splitext(path)[0] + real_ext
    if os.path.exists(new_path):
        new_path = os.path.splitext(path)[0] + "_" + str(int(time.time())) + real_ext
    os.rename(path, new_path)
    return new_path


async def download_video(url: str, path: str, s: aiohttp.ClientSession, min_size: int = 100 * 1024, expect_mp4: bool = True) -> int:
    """下载视频/图片，加 Referer 防盗链；校验响应头 Content-Length 与最小大小

    min_size: 最小可接受字节数(默认 100KB)。抖音视频通常 >100KB，
              CDN 反爬返回的错误页/占位文件远小于此，可提前识别。
    expect_mp4: True 时校验 MP4 文件头（ftyp box）；图片传 False。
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
        if expect_mp4:
            # 验证 MP4 文件头（ftyp box 位于字节 4-7）
            with open(path, "rb") as f:
                header = f.read(8)
            if len(header) >= 8 and header[4:8] != b"ftyp" and not (path.endswith(".gif") or path.endswith(".webp")):
                os.remove(path)
                raise Exception("下载文件非有效视频（文件头非 MP4），CDN 可能返回了错误页面")
        return size


def safe_filename(author: str, desc: str, cache_dir: str, suffix: str = ".mp4", index: int | None = None, live: bool = False) -> str:
    """生成安全的文件名，冲突时自动追加时间戳

    suffix: 文件扩展名（默认 .mp4；图片传 .jpg/.webp 等）
    index: 图集第几张（多图时拼 {名}_{N}）
    live: 实况图标记（拼 {名}_live_{N}）
    """
    # 只保留 中文字符/字母/数字/下划线/连字符，其余（含 U+115F 等不可见字符）替换为 _
    safe = re.sub(r'[^\u4e00-\u9fffA-Za-z0-9_-]', '_', f"{author}_{desc}")[:60]
    safe = safe.strip("_") or "douyin_work"  # 作者/标题为不可见字符时兜底
    if live:
        safe = f"{safe}_live_{index}"
    elif index is not None:
        safe = f"{safe}_{index}"
    filename = f"{safe}{suffix}"
    path = os.path.join(cache_dir, filename)
    if os.path.exists(path):
        timestamp = int(time.time())
        filename = f"{safe}_{timestamp}{suffix}"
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
            # 判断链接类型：直接是 /share/user/ 或重定向后是 /user/ 都走用户主页流程
            link_type = detect_link_type(url)
            if link_type == "work" and re.search(r'v\.douyin\.com', url):
                # 短链需要先解析重定向目标
                async with s.get(url, headers={"User-Agent": UA}, allow_redirects=False, timeout=10) as resp:
                    if 300 <= resp.status < 400 and "Location" in resp.headers:
                        target = resp.headers["Location"]
                    else:
                        async with s.get(url, headers={"User-Agent": UA}, timeout=10) as r2:
                            target = str(r2.url)
                if "/user/" in target:
                    link_type = "user"

            if link_type == "user":
                async def _get_sec_uid():
                    return await extract_sec_uid(url, s)
                sec_uid = await retry_async(_get_sec_uid, retryable=is_retryable_http, ctx=" [用户解析]")
                print(f"📌 sec_uid: {sec_uid}", flush=True)

                async def _fetch_profile():
                    return await get_user_profile(sec_uid, s)
                user = await retry_async(_fetch_profile, retryable=is_retryable_http, ctx=" [用户API]")
                print_user_profile(user)

                # 作品列表（需要签名；失败不影响主页信息输出）
                try:
                    async def _fetch_posts():
                        return await get_user_posts(sec_uid, s)
                    posts = await retry_async(_fetch_posts, retryable=is_retryable_http, ctx=" [作品列表]")
                    print_user_posts(posts)
                    # 完整清单导出 CSV（MEDIA 发送用）
                    csv_path = export_posts_csv(posts, user.get("nickname", "douyin_user"), cache_dir)
                    if csv_path:
                        print(f"\n📄 完整作品清单: {csv_path}", flush=True)
                        print(f"DOWNLOAD_PATH:{csv_path}", flush=True)
                except Exception as e:
                    print(f"\n⚠️ 作品列表获取失败（主页信息不受影响）: {e}", flush=True)

                print("\n✅ 用户信息获取成功（仅文本信息，不下载文件）", flush=True)
                sys.exit(0)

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

            media_type = detect_media_type(detail)
            downloaded_paths: list[str] = []

            if media_type == "video":
                video_url = extract_play_url(detail)
                print(f"📹 无水印直链: {video_url[:120]}...", flush=True)

                path = safe_filename(author, desc, cache_dir)

                async def _download():
                    return await download_video(video_url, path, s)
                print("⬇️ 正在下载...", flush=True)
                size = await retry_async(_download, retryable=is_retryable_http, ctx=" [下载]")
                size_mb = size / 1024 / 1024
                print(f"✅ 下载完成: {path} ({size_mb:.1f} MB)", flush=True)
                downloaded_paths.append(path)
            else:
                # 图集/实况图：逐张下载（静态图 + 实况动态视频）
                images = extract_image_urls(detail)
                if not images:
                    raise ValueError("图集元数据解析失败，未找到图片直链")
                live_count = sum(1 for it in images if it["is_live"])
                print(f"🖼️ 检测到{'实况图' if live_count else '图集'}: {len(images)} 张", flush=True)
                if live_count:
                    print(f"  ⚡ {live_count} 张为实况图（含动态视频）", flush=True)
                for idx, item in enumerate(images, start=1):
                    ext = infer_image_ext(item["url"])
                    path = safe_filename(author, desc, cache_dir, suffix=ext, index=idx, live=False)

                    async def _download_img(candidates=item["candidates"], p=path):
                        # 候选镜像逐个尝试（CDN 镜像可能部分失效，全挂才算失败）
                        last_err: Exception | None = None
                        for cand in candidates:
                            try:
                                return await download_video(cand, p, s, min_size=10 * 1024, expect_mp4=False)
                            except Exception as e:
                                last_err = e
                                print(f"    ↪ 候选镜像失败，尝试下一个: {str(e)[:60]}", flush=True)
                        raise last_err or Exception("所有候选镜像均失败")
                    print(f"⬇️ 下载图片 {idx}/{len(images)}...", flush=True)
                    try:
                        size = await retry_async(_download_img, retryable=is_retryable_http, ctx=" [下载]")
                        # 候选镜像可能 webp/jpeg 混用，按文件头修正扩展名
                        path = fix_image_ext(path)
                        print(f"✅ 图片 {idx}: {path} ({size/1024:.0f} KB)", flush=True)
                        downloaded_paths.append(path)
                    except Exception as e:
                        print(f"⚠️ 图片 {idx} 下载失败: {e}", flush=True)

                    # 实况图动态视频（方案 A）
                    if item.get("live_url"):
                        live_path = safe_filename(author, desc, cache_dir, suffix=".mp4", index=idx, live=True)

                        async def _download_live(url=item["live_url"], p=live_path):
                            return await download_video(url, p, s, min_size=10 * 1024, expect_mp4=True)
                        print(f"⬇️ 下载实况视频 {idx}/{len(images)}...", flush=True)
                        try:
                            size = await retry_async(_download_live, retryable=is_retryable_http, ctx=" [下载]")
                            print(f"✅ 实况 {idx}: {live_path} ({size/1024:.0f} KB)", flush=True)
                            downloaded_paths.append(live_path)
                        except Exception as e:
                            print(f"⚠️ 实况视频 {idx} 下载失败: {e}", flush=True)

            # 输出文件路径（调用者负责复制到平台 allowlist 目录后再发送）
            for p in downloaded_paths:
                print(f"\nDOWNLOAD_PATH:{p}", flush=True)

    except Exception as e:
        print(f"❌ 失败: {e}", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())