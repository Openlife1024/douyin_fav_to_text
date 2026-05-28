#!/usr/bin/env python3
"""
抖音收藏视频转文字 - 主入口

两种模式:
  1. 数据导出模式 (--zip / --dir / --json): 解析抖音官方导出的 ZIP 文件
  2. 网页抓取模式 (--crawl --cookies cookies.json): 通过 Cookie 调用 API 直接抓取收藏

流程:
  获取视频列表 → 下载视频 → 提取音频 → 语音转文字（Whisper GPU） → 保存 Markdown

使用:
  # 网页抓取模式（推荐）
  python main.py --crawl --cookies cookies.json

  # 数据导出模式
  python main.py --zip ~/Downloads/douyin_export.zip

  # 仅验证登录
  python main.py --crawl --cookies cookies.json --verify-only

特性:
  - 断点续传：已下载/已转写的自动跳过
  - 进度保存：中断后可继续
  - GPU 加速：自动检测 CUDA
"""

import os
import sys
import json
import logging
import argparse
from datetime import datetime

# Windows 控制台 UTF-8 编码修复
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# 将项目根目录加入 Python 路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import (
    DATA_EXPORT_ZIP,
    VIDEO_DIR,
    AUDIO_DIR,
    OUTPUT_DIR,
    WHISPER_MODEL,
    WHISPER_LANGUAGE,
    MAX_CONCURRENT_DOWNLOADS,
    REQUEST_INTERVAL,
    SKIP_EXISTING_VIDEOS,
    SKIP_EXISTING_TRANSCRIPTIONS,
    COOKIE_FILE,
    PROGRESS_FILE,
    GROUP_BY_FOLDER,
)
from modules.parser import DouyinDataParser
from modules.crawler import DouyinWebCrawler, CookieHelper, get_cookie_guide
from modules.crawler_playwright import PlaywrightCrawler
from modules.downloader import VideoDownloader
from modules.audio_extractor import AudioExtractor
from modules.transcriber import WhisperTranscriber
from modules.storage import MarkdownStorage

# 日志配置
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("main")


class ProgressTracker:
    """进度追踪，支持断点续传"""

    def __init__(self, progress_file: str):
        self.progress_file = progress_file
        self.data = self._load()

    def _load(self) -> dict:
        if os.path.exists(self.progress_file):
            try:
                with open(self.progress_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except (json.JSONDecodeError, IOError):
                pass
        return {
            "stage": "init",
            "total_videos": 0,
            "completed": {
                "downloaded": [],
                "transcribed": [],
                "saved": [],
            },
            "failed": {
                "download": [],
                "transcribe": [],
            },
            "started_at": None,
            "updated_at": None,
        }

    def save(self):
        self.data["updated_at"] = datetime.now().isoformat()
        with open(self.progress_file, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)

    def set_stage(self, stage: str):
        self.data["stage"] = stage
        if stage == "init" and not self.data["started_at"]:
            self.data["started_at"] = datetime.now().isoformat()
        self.save()

    def mark_downloaded(self, video_id: str):
        if video_id not in self.data["completed"]["downloaded"]:
            self.data["completed"]["downloaded"].append(video_id)
        self.save()

    def mark_transcribed(self, video_id: str):
        if video_id not in self.data["completed"]["transcribed"]:
            self.data["completed"]["transcribed"].append(video_id)
        self.save()

    def mark_saved(self, video_id: str):
        if video_id not in self.data["completed"]["saved"]:
            self.data["completed"]["saved"].append(video_id)
        self.save()

    def is_downloaded(self, video_id: str) -> bool:
        return video_id in self.data["completed"]["downloaded"]

    def is_transcribed(self, video_id: str) -> bool:
        return video_id in self.data["completed"]["transcribed"]

    def is_saved(self, video_id: str) -> bool:
        return video_id in self.data["completed"]["saved"]


def check_gpu() -> tuple[bool, str, str]:
    """检测 GPU 可用性，返回 (has_gpu, device, compute_type)"""
    try:
        import torch
        if torch.cuda.is_available():
            gpu_name = torch.cuda.get_device_name(0)
            gpu_memory = torch.cuda.get_device_properties(0).total_memory / (1024**3)
            print(f"✅ GPU 可用: {gpu_name} ({gpu_memory:.1f} GB)")
            return True, "cuda", "float16"
        else:
            print("⚠️ CUDA 不可用，将使用 CPU 模式（速度较慢）")
            return False, "cpu", "int8"
    except ImportError:
        print("⚠️ PyTorch 未安装，将使用 CPU 模式")
        return False, "cpu", "int8"


def download_stage(videos, args, tracker, cookie_file):
    """下载阶段"""
    if args.skip_download:
        print("\n⏭️ 跳过下载阶段")
        for v in videos:
            title = v.get("title", "")
            for ext in (".mp4", ".webm", ".mkv"):
                candidate = os.path.join(
                    args.video_dir or VIDEO_DIR,
                    f"{VideoDownloader._safe_filename(title)[:80]}{ext}"
                )
                if os.path.exists(candidate):
                    v["video_path"] = candidate
                    break
        found = sum(1 for v in videos if "video_path" in v)
        print(f"   从已有文件匹配到 {found}/{len(videos)} 个视频")
        return

    downloader = VideoDownloader(
        args.video_dir or VIDEO_DIR,
        cookie_file=cookie_file,
    )

    remaining = [
        v for v in videos
        if not (SKIP_EXISTING_VIDEOS and tracker.is_downloaded(
            v.get("video_id", v.get("title", ""))
        ))
    ]

    if remaining:
        success, failed = downloader.download_batch(
            remaining,
            max_concurrent=args.concurrent or MAX_CONCURRENT_DOWNLOADS,
            interval=args.interval or REQUEST_INTERVAL,
        )
        for v in success:
            tracker.mark_downloaded(v.get("video_id", v.get("title", "")))
        tracker.set_stage("downloaded")
    else:
        print("\n⏭️ 所有视频已下载，跳过")


def extract_stage(videos, args, tracker):
    """音频提取阶段"""
    if args.skip_extract:
        print("\n⏭️ 跳过音频提取阶段")
        return

    extractor = AudioExtractor(args.audio_dir or AUDIO_DIR)
    videos_with_video = [v for v in videos if "video_path" in v]
    if videos_with_video:
        extractor.extract_batch(videos_with_video)


def transcribe_stage(videos, args, tracker, device, compute_type):
    """语音转文字阶段"""
    if args.skip_transcribe:
        print("\n⏭️ 跳过语音转文字阶段")
        return

    transcriber = WhisperTranscriber(
        model_size=args.model or WHISPER_MODEL,
        device=device,
        compute_type=compute_type,
        language=WHISPER_LANGUAGE,
    )

    videos_with_audio = [v for v in videos if v.get("audio_path")]
    remaining = [
        v for v in videos_with_audio
        if not (SKIP_EXISTING_TRANSCRIPTIONS and tracker.is_transcribed(
            v.get("video_id", v.get("title", ""))
        ))
    ]

    if remaining:
        success, failed = transcriber.transcribe_batch(remaining)
        for v in success:
            v["_model"] = args.model or WHISPER_MODEL
            tracker.mark_transcribed(v.get("video_id", v.get("title", "")))
        tracker.set_stage("transcribed")
    else:
        print("\n⏭️ 所有视频已转写，跳过")


def save_stage(videos, args, tracker):
    """保存阶段"""
    storage = MarkdownStorage(
        args.output or OUTPUT_DIR,
        group_by_folder=GROUP_BY_FOLDER,
    )
    transcribed_videos = [v for v in videos if v.get("transcription")]
    if transcribed_videos:
        storage.save_batch(transcribed_videos)
        storage.save_summary(transcribed_videos)
        for v in transcribed_videos:
            tracker.mark_saved(v.get("video_id", v.get("title", "")))
        tracker.set_stage("saved")
    else:
        print("\n⚠️ 没有可保存的转写结果")
    return len(transcribed_videos)


def print_completion(videos, transcribed_count, args):
    """打印完成摘要"""
    print(f"\n{'='*60}")
    print("🎉 处理完成！")
    print(f"{'='*60}")

    total = len(videos)
    downloaded = len([v for v in videos if v.get("video_path")])
    print(f"  总视频数: {total}")
    print(f"  已下载: {downloaded}")
    print(f"  已转写: {transcribed_count}")
    print(f"  输出目录: {args.output or OUTPUT_DIR}")

    if transcribed_count > 0:
        print(f"\n  查看结果:")
        print(f"    cd {args.output or OUTPUT_DIR}")
        print(f"    # 每个视频一个 Markdown 文件")
        print(f"    # INDEX.md 是总索引")


def run_export_pipeline(args):
    """数据导出模式流水线"""
    source = args.zip or args.dir or args.json or DATA_EXPORT_ZIP
    print(f"\n📂 数据源: {source}\n")

    parser = DouyinDataParser(source)
    videos = parser.parse(auto_explore=not args.parse_only)

    if args.parse_only:
        parser.print_summary()
        return

    if not videos:
        print("❌ 没有解析到视频数据")
        return

    parser.print_summary()
    return videos


def run_browser_crawl_pipeline(args, tracker):
    """Playwright 浏览器抓取模式"""
    if not args.cookies:
        print("❌ 需要指定 --cookies 参数（Cookie JSON 文件路径）")
        print(get_cookie_guide())
        return None

    if not os.path.exists(args.cookies):
        print(f"❌ Cookie 文件不存在: {args.cookies}")
        return None

    print(get_cookie_guide())
    print("🌐 启动 Playwright 浏览器抓取模式...")
    print("   此模式使用真实 Chrome 浏览器，可绕过 JS 签名验证。\n")

    crawler = PlaywrightCrawler(args.cookies)
    headless = not getattr(args, "no_headless", False)

    videos = crawler.fetch_favorites(
        headless=headless,
        max_videos=args.max_videos or 0,
    )

    if not videos:
        print("❌ 未抓取到任何收藏视频")
        return None

    crawler.print_summary()
    tracker.data["total_videos"] = len(videos)
    tracker.set_stage("crawled")

    # 保存到 JSON 方便断点续传
    cache_file = os.path.join(
        os.path.dirname(args.cookies), "favorites_cache.json"
    )
    with open(cache_file, "w", encoding="utf-8") as f:
        json.dump(videos, f, ensure_ascii=False, indent=2)
    print(f"💾 数据已缓存: {cache_file}")

    # 生成 Netscape Cookie 供后续 yt-dlp 使用
    cookie_netscape = os.path.join(
        os.path.dirname(args.cookies), "cookies_netscape.txt"
    )
    with open(args.cookies, "r") as f:
        cookies_data = json.load(f)
    CookieHelper.to_netscape(
        {c["name"]: c["value"]
         for c in (cookies_data if isinstance(cookies_data, list)
                   else [{"name": k, "value": v} for k, v in cookies_data.items()])},
        cookie_netscape,
    )

    return videos, cookie_netscape


def run_crawl_pipeline(args, tracker):
    """网页抓取模式流水线（纯 HTTP，可能被签名拦截）"""
    if not args.cookies:
        print("❌ 需要指定 --cookies 参数")
        print(get_cookie_guide())
        return None

    print(get_cookie_guide())

    crawler = DouyinWebCrawler(args.cookies)

    # 验证登录
    print("🔐 验证登录状态...")
    if not crawler.verify_login():
        print("\n❌ 登录验证失败！")
        print("   可能原因:")
        print("   1. Cookie 已过期 → 重新从浏览器导出")
        print("   2. 抖音账号被登出 → 重新登录 douyin.com")
        print("   3. Cookie 格式不正确 → 使用 JSON 格式")
        print("\n   💡 建议改用浏览器模式:")
        print("      python main.py --crawl-browser --cookies cookies.json")
        return None

    if args.verify_only:
        print("\n✅ Cookie 有效！可以继续运行。")
        return None

    # 保存 Netscape 格式 Cookie 供 yt-dlp 使用
    cookie_netscape = os.path.join(
        os.path.dirname(args.cookies), "cookies_netscape.txt"
    )
    CookieHelper.to_netscape(crawler.cookies, cookie_netscape)
    logger.info(f"Netscape Cookie 已保存: {cookie_netscape}")

    # 抓取收藏列表
    videos = crawler.fetch_favorites(max_count=args.max_videos or 0)
    if not videos:
        print("❌ 未抓取到任何收藏视频")
        print("   可能原因:")
        print("   1. 账号没有收藏任何视频")
        print("   2. API 接口已变更 → 需要更新抓取逻辑")
        return None

    crawler.print_summary()
    tracker.data["total_videos"] = len(videos)
    tracker.set_stage("crawled")

    return videos, cookie_netscape


def run_pipeline(args):
    """执行完整流水线"""
    print("=" * 60)
    print("🎬 抖音收藏视频转文字工具")
    print("=" * 60)
    print()

    # 检测 GPU
    has_gpu, device, compute_type = check_gpu()

    # 进度追踪
    tracker = ProgressTracker(args.progress or PROGRESS_FILE)

    # ============================================================
    # 阶段 1: 获取视频列表
    # ============================================================
    cookie_file = None

    if args.crawl_browser:
        # Playwright 浏览器抓取模式（推荐）
        result = run_browser_crawl_pipeline(args, tracker)
        if result is None:
            return
        videos, cookie_file = result
    elif args.crawl:
        # 纯 HTTP 抓取模式（可能被签名拦截）
        result = run_crawl_pipeline(args, tracker)
        if result is None:
            return
        videos, cookie_file = result
    else:
        # 数据导出模式
        videos = run_export_pipeline(args)
        if videos is None:
            return
        cookie_file = args.cookies or COOKIE_FILE

    if not videos:
        return

    # ============================================================
    # 阶段 2-5: 下载 → 提取音频 → 转写 → 保存
    # ============================================================
    download_stage(videos, args, tracker, cookie_file)
    extract_stage(videos, args, tracker)
    transcribe_stage(videos, args, tracker, device, compute_type)
    transcribed_count = save_stage(videos, args, tracker)
    print_completion(videos, transcribed_count, args)


def main():
    parser = argparse.ArgumentParser(
        description="抖音收藏视频转文字工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
═══════════════════════════════════════════════════════════════
  浏览器抓取模式（推荐！可绕过 JS 签名验证）:
    python main.py --crawl-browser --cookies cookies.json
    python main.py --crawl-browser --cookies cookies.json --max-videos 50
    python main.py --crawl-browser --cookies cookies.json --no-headless  # 可见浏览器

  HTTP 抓取模式（可能不能用）:
    python main.py --crawl --cookies cookies.json --verify-only

  数据导出模式（需要抖音个人数据下载）:
    python main.py --zip ~/Downloads/douyin_export.zip
    python main.py --parse-only --zip ./export.zip

  常用选项:
    python main.py --crawl-browser --cookies cookies.json --skip-download
    python main.py --crawl-browser --cookies cookies.json --model large-v3
═══════════════════════════════════════════════════════════════
        """,
    )

    # --- 网页抓取模式 ---
    parser.add_argument(
        "--crawl", action="store_true",
        help="HTTP 抓取模式：纯 API 调用（可能被抖音签名拦截）"
    )
    parser.add_argument(
        "--crawl-browser", action="store_true",
        help="浏览器抓取模式（推荐）：Playwright 真实浏览器，可绕过签名验证"
    )
    parser.add_argument(
        "--no-headless", action="store_true",
        help="浏览器抓取时显示窗口（可看到操作过程）"
    )
    parser.add_argument(
        "--cookies", default=None,
        help="Cookie 文件路径（JSON 格式，浏览器插件导出）"
    )
    parser.add_argument(
        "--max-videos", type=int, default=0,
        help="最多抓取视频数（0=全部）"
    )
    parser.add_argument(
        "--verify-only", action="store_true",
        help="仅验证 Cookie 是否有效"
    )
    parser.add_argument(
        "--cookie-guide", action="store_true",
        help="显示 Cookie 获取指南后退出"
    )

    # --- 数据导出模式 ---
    src_group = parser.add_mutually_exclusive_group()
    src_group.add_argument("--zip", help="抖音导出的 ZIP 文件路径")
    src_group.add_argument("--dir", help="已解压的数据目录")
    src_group.add_argument("--json", help="直接指定 JSON 文件")
    parser.add_argument("--parse-only", action="store_true",
                       help="仅解析并显示数据结构")

    # --- 流水线控制 ---
    parser.add_argument("--skip-download", action="store_true")
    parser.add_argument("--skip-extract", action="store_true")
    parser.add_argument("--skip-transcribe", action="store_true")

    # --- 参数覆盖 ---
    parser.add_argument("--model", default=None,
                       help=f"Whisper 模型 (默认: {WHISPER_MODEL})")
    parser.add_argument("--concurrent", type=int, default=None,
                       help=f"下载并发数 (默认: {MAX_CONCURRENT_DOWNLOADS})")
    parser.add_argument("--interval", type=float, default=None,
                       help=f"下载间隔秒数 (默认: {REQUEST_INTERVAL})")
    parser.add_argument("--output", default=None,
                       help=f"输出目录 (默认: {OUTPUT_DIR})")
    parser.add_argument("--video-dir", default=None,
                       help=f"视频存放目录 (默认: {VIDEO_DIR})")
    parser.add_argument("--audio-dir", default=None,
                       help=f"音频存放目录 (默认: {AUDIO_DIR})")
    parser.add_argument("--progress", default=None,
                       help=f"进度文件路径 (默认: {PROGRESS_FILE})")

    args = parser.parse_args()

    # --cookie-guide
    if args.cookie_guide:
        print(get_cookie_guide())
        return

    # 模式选择
    if args.crawl_browser:
        run_pipeline(args)
        return

    if args.crawl:
        run_pipeline(args)
        return

    # 数据导出模式
    if not any([args.zip, args.dir, args.json, args.parse_only]):
        default = DATA_EXPORT_ZIP
        if os.path.exists(default):
            args.zip = default
        else:
            print("❌ 请指定数据源或使用抓取模式")
            print()
            print("  网页抓取模式（推荐）:")
            print("    python main.py --crawl --cookies cookies.json")
            print()
            print("  数据导出模式:")
            print("    python main.py --zip 导出文件.zip")
            print()
            print("  获取 Cookie 指南:")
            print("    python main.py --cookie-guide")
            return

    run_pipeline(args)


if __name__ == "__main__":
    main()
