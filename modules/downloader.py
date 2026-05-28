"""
视频下载模块 - 基于 yt-dlp 下载抖音视频

支持：
1. yt-dlp 主下载方案（稳定，支持批量）
2. 纯 requests 备用方案
"""

import os
import sys
import time
import logging
import subprocess
import json
import re
from typing import Optional
from concurrent.futures import ThreadPoolExecutor, as_completed

logger = logging.getLogger(__name__)


class VideoDownloader:
    """下载抖音收藏视频"""

    # 多路复用模式，每种类型一个实例
    BLOCK_SIZE = 1024 * 1024  # 1MB

    def __init__(self, video_dir: str, cookie_file: Optional[str] = None):
        self.video_dir = video_dir
        self.cookie_file = cookie_file
        os.makedirs(video_dir, exist_ok=True)

        # 检查 yt-dlp 是否可用
        self._ytdlp_available = self._check_ytdlp()

    def _check_ytdlp(self) -> bool:
        """检查 yt-dlp 是否安装"""
        # 先尝试 PATH 中的 yt-dlp 命令
        try:
            result = subprocess.run(
                ["yt-dlp", "--version"],
                capture_output=True,
                timeout=10,
            )
            if result.returncode == 0:
                logger.info(f"yt-dlp 版本: {result.stdout.decode('utf-8', errors='replace').strip()}")
                return True
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass

        # 再尝试 python -m yt_dlp
        try:
            result = subprocess.run(
                [sys.executable, "-m", "yt_dlp", "--version"],
                capture_output=True,
                timeout=10,
            )
            if result.returncode == 0:
                logger.info(f"yt-dlp 可用 (via python -m): {result.stdout.decode('utf-8', errors='replace').strip()}")
                return True
        except (subprocess.TimeoutExpired,):
            pass

        logger.debug("yt-dlp 未安装，CDN 直链下载不受影响")
        return False

    def download_video(self, video_info: dict) -> Optional[str]:
        """
        下载单个视频

        优先级：
        1. video_url（CDN 直链，来自 Playwright 抓取）
        2. share_url（分享链接，通过 yt-dlp 或解析服务）

        Args:
            video_info: 包含 video_url, share_url, video_id, title 等信息

        Returns:
            下载后的视频文件路径，失败返回 None
        """
        share_url = video_info.get("share_url", "")
        video_url = video_info.get("video_url", "")
        video_id = video_info.get("video_id", "")
        title = video_info.get("title", video_id or "unknown")

        if not video_url and not share_url and not video_id:
            logger.warning(f"跳过无链接无ID的视频: {title}")
            return None

        # 清理文件名中的非法字符
        safe_title = self._safe_filename(title)[:80]
        output_path = os.path.join(self.video_dir, f"{safe_title}.mp4")

        # 如果已存在，跳过
        if os.path.exists(output_path):
            logger.info(f"跳过已下载: {safe_title}")
            return output_path

        # 策略1：CDN 直链直接下载（Playwright 抓取的 video_url）
        if video_url:
            result = self._download_direct(video_url, output_path)
            if result:
                return result

        # 策略2：yt-dlp 处理分享链接
        if self._ytdlp_available and share_url:
            result = self._download_with_ytdlp(share_url, output_path, video_id)
            if result:
                return result

        # 策略3：备用请求解析分享链接
        if share_url:
            result = self._download_with_requests(share_url, output_path, video_id)
            if result:
                return result

        logger.error(f"下载失败: {title} ({share_url[:60] if share_url else video_url[:60]})")
        return None

    def _download_direct(self, url: str, output_path: str) -> Optional[str]:
        """直接从 CDN 链接下载视频（video_url 来自 Playwright 抓取）"""
        try:
            import requests
        except ImportError:
            return None

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0.0.0 Safari/537.36"
            ),
            "Referer": "https://www.douyin.com/",
            "Accept": "*/*",
        }

        try:
            logger.info(f"CDN 直链下载: {url[:80]}...")
            resp = requests.get(url, headers=headers, timeout=120, stream=True)

            if resp.status_code != 200:
                logger.warning(f"CDN 返回 {resp.status_code}，可能链接已过期")
                return None

            content_type = resp.headers.get("content-type", "")
            total_size = int(resp.headers.get("content-length", 0))

            if total_size == 0 and "video" not in content_type:
                logger.warning(f"非视频响应: content-type={content_type}")
                return None

            downloaded = 0
            with open(output_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=self.BLOCK_SIZE):
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)

            # 验证完整性
            if total_size > 0 and downloaded < total_size * 0.9:
                logger.warning(f"下载不完整: {downloaded}/{total_size}")
                os.remove(output_path)
                return None

            size_mb = downloaded / (1024 * 1024)
            logger.info(f"CDN 下载成功: {os.path.basename(output_path)} ({size_mb:.1f} MB)")
            return output_path

        except Exception as e:
            logger.warning(f"CDN 下载异常: {e}")
            if os.path.exists(output_path):
                os.remove(output_path)
            return None

    def _download_with_ytdlp(
        self, url: str, output_path: str, video_id: str
    ) -> Optional[str]:
        """使用 yt-dlp 下载视频"""
        # 去掉扩展名，yt-dlp 会自动添加
        output_template = output_path.replace(".mp4", "")

        cmd = [
            "yt-dlp",
            url,
            "-o", f"{output_template}.%(ext)s",
            "--no-playlist",
            "--no-check-certificates",
            "--socket-timeout", "30",
            "--retries", "3",
            "--format", "best[ext=mp4]/best",
            "--merge-output-format", "mp4",
            "--quiet",
            "--no-warnings",
        ]

        # 如果有 cookie 文件
        if self.cookie_file and os.path.exists(self.cookie_file):
            cmd.extend(["--cookies", self.cookie_file])

        try:
            logger.info(f"yt-dlp 下载: {url[:60]}...")
            result = subprocess.run(cmd, capture_output=True, timeout=180)

            if result.returncode == 0:
                # yt-dlp 可能添加了扩展名如 .webm
                actual_path = output_template + ".mp4"
                if os.path.exists(actual_path):
                    logger.info(f"下载成功: {os.path.basename(actual_path)}")
                    return actual_path

                # 查找生成的任何视频文件
                base_dir = os.path.dirname(output_template)
                base_name = os.path.basename(output_template)
                for f in os.listdir(base_dir):
                    if f.startswith(base_name) and f.endswith((".mp4", ".webm", ".mkv")):
                        found = os.path.join(base_dir, f)
                        logger.info(f"下载成功: {f}")
                        return found

                logger.warning(f"yt-dlp 返回成功但未找到输出文件")
            else:
                logger.debug(f"yt-dlp 失败: {result.stderr[:200]}")

        except subprocess.TimeoutExpired:
            logger.warning(f"yt-dlp 超时: {url[:60]}")
        except Exception as e:
            logger.warning(f"yt-dlp 异常: {e}")

        return None

    def _download_with_requests(
        self, url: str, output_path: str, video_id: str
    ) -> Optional[str]:
        """备用方案：先解析无水印链接再直接下载"""
        try:
            import requests
        except ImportError:
            logger.warning("requests 未安装")
            return None

        # 尝试通过第三方 API 解析无水印链接
        clean_url = self._resolve_douyin_url(url, video_id)
        if not clean_url:
            return None

        try:
            headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                "Referer": "https://www.douyin.com/",
            }

            logger.info(f"直链下载: {clean_url[:80]}...")
            resp = requests.get(clean_url, headers=headers, timeout=120, stream=True)

            if resp.status_code == 200 and "video" in resp.headers.get("content-type", ""):
                total_size = int(resp.headers.get("content-length", 0))
                downloaded = 0

                with open(output_path, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=self.BLOCK_SIZE):
                        if chunk:
                            f.write(chunk)
                            downloaded += len(chunk)

                if total_size > 0 and downloaded < total_size * 0.9:
                    logger.warning(f"下载不完整: {downloaded}/{total_size}")
                    os.remove(output_path)
                    return None

                logger.info(f"直链下载成功: {os.path.basename(output_path)}")
                return output_path
            else:
                logger.warning(f"直链下载失败: HTTP {resp.status_code}")

        except Exception as e:
            logger.warning(f"直链下载异常: {e}")

        return None

    def _resolve_douyin_url(
        self, share_url: str, video_id: str
    ) -> Optional[str]:
        """解析抖音分享链接，获取无水印视频直链"""
        try:
            import requests
        except ImportError:
            return None

        # 尝试多个解析服务
        api_endpoints = [
            # 这些是常见的免费解析 API，可用性会变化
            f"https://api.xygeng.cn/douyin/video?url={share_url}",
        ]

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36"
            ),
        }

        for api in api_endpoints:
            try:
                resp = requests.get(api, headers=headers, timeout=15)
                if resp.status_code == 200:
                    data = resp.json()
                    # 尝试常见字段
                    video_url = (
                        data.get("data", {}).get("video_url")
                        or data.get("data", {}).get("url")
                        or data.get("video_url")
                        or data.get("url")
                    )
                    if video_url:
                        return video_url
            except Exception:
                continue

        # 如果没有解析成功，尝试直接从抖音短链接跳转
        try:
            resp = requests.get(
                share_url,
                headers=headers,
                allow_redirects=True,
                timeout=15,
            )
            # 从重定向后的 URL 提取 video ID
            final_url = resp.url
            match = re.search(r'/video/(\d+)', final_url)
            if match:
                vid = match.group(1)
                logger.info(f"解析到视频ID: {vid}")
                # 可进一步调用解析API
        except Exception:
            pass

        return None

    def download_batch(
        self, videos: list[dict], max_concurrent: int = 3, interval: float = 2.0
    ) -> tuple[list[dict], list[dict]]:
        """
        批量下载视频

        Args:
            videos: 视频信息列表
            max_concurrent: 最大并发数
            interval: 每次请求间隔（秒）

        Returns:
            (成功列表, 失败列表)
        """
        success = []
        failed = []
        total = len(videos)
        completed = 0

        print(f"\n{'='*60}")
        print(f"📥 开始下载 {total} 个视频（并发数: {max_concurrent}）")
        print(f"{'='*60}\n")

        with ThreadPoolExecutor(max_workers=max_concurrent) as executor:
            futures = {}

            for i, video in enumerate(videos):
                # 添加间隔避免限流
                if i > 0:
                    time.sleep(interval / max_concurrent)

                future = executor.submit(self.download_video, video)
                futures[future] = video

            for future in as_completed(futures):
                video = futures[future]
                completed += 1

                try:
                    result = future.result(timeout=300)
                    if result:
                        video["video_path"] = result
                        success.append(video)
                        print(f"  [{completed}/{total}] ✅ {video.get('title', '')[:40]}")
                    else:
                        failed.append(video)
                        print(f"  [{completed}/{total}] ❌ {video.get('title', '')[:40]}")
                except Exception as e:
                    failed.append(video)
                    logger.error(f"下载异常: {e}")
                    print(f"  [{completed}/{total}] ❌ {video.get('title', '')[:40]}")

        print(f"\n📊 下载完成: 成功 {len(success)} / 失败 {len(failed)}")
        return success, failed

    @staticmethod
    def _safe_filename(name: str) -> str:
        """清理文件名中的非法字符"""
        # 移除或替换 Windows/Linux 非法文件名字符
        illegal_chars = r'[<>:"/\\|?*\x00-\x1f]'
        safe = re.sub(illegal_chars, "_", name)
        safe = safe.strip(". ")
        if not safe:
            safe = "untitled"
        return safe
