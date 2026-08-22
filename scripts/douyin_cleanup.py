#!/usr/bin/env python3
"""douyin_cleanup.py — 清理抖音下载目录中超过 3 天的文件

cronjob 每天执行一次。删除抖音下载目录（~/.hermes/cache/images/）中
超过 N 天的文件。**pcs（~/picture/）永不清理**——那是用户明确保留的地方。

用法：
    python3 douyin_cleanup.py                  # 实际删除
    python3 douyin_cleanup.py --dry-run         # 只预览不删
    python3 douyin_cleanup.py --days 7          # 保留 7 天
"""
import argparse
import os
import time
import sys

# 抖音下载目录（微信发送的 MEDIA allowlist 路径）——3 天自动清理
DL_DIR = os.path.expanduser("~/.hermes/cache/images")
# pcs 永久保留，绝不清理
PCS_DIR = os.path.expanduser("~/picture")

def main():
    ap = argparse.ArgumentParser(description="清理抖音下载目录中过期的文件")
    ap.add_argument("--dry-run", action="store_true", help="只预览不删除")
    ap.add_argument("--days", type=int, default=3, help="保留天数（默认 3）")
    ap.add_argument("--dir", default=DL_DIR, help="目标目录（默认 ~/.hermes/cache/images）")
    args = ap.parse_args()

    target = os.path.expanduser(args.dir)
    # 安全护栏：绝不清理 pcs
    if os.path.realpath(target) == os.path.realpath(PCS_DIR):
        print("❌ pcs（~/picture/）是永久保留目录，拒绝清理")
        sys.exit(2)
    if not os.path.isdir(target):
        print(f"✅ 目录不存在，无需清理: {target}")
        sys.exit(0)

    cutoff = time.time() - args.days * 86400
    removed = 0
    skipped = 0

    for fname in os.listdir(target):
        fpath = os.path.join(target, fname)
        if not os.path.isfile(fpath):
            continue
        mtime = os.path.getmtime(fpath)
        if mtime < cutoff:
            if args.dry_run:
                print(f"  [DRY] 待删除: {fname} ({_age(mtime)} 天前)")
            else:
                os.remove(fpath)
                print(f"  ✅ 已删除: {fname}")
            removed += 1
        else:
            skipped += 1

    print(f"\n{'[DRY] ' if args.dry_run else ''}清理完成：删除 {removed} 个，保留 {skipped} 个")

def _age(mtime):
    return round((time.time() - mtime) / 86400, 1)

if __name__ == "__main__":
    main()