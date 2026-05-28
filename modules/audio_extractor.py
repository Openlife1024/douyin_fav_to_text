"""
音频提取模块 - 使用 ffmpeg 从视频中提取音频

格式优化为 Whisper 最佳输入：16kHz, 单声道, WAV
"""

import os
import logging
import subprocess
import shutil
from typing import Optional
from concurrent.futures import ThreadPoolExecutor, as_completed

logger = logging.getLogger(__name__)


class AudioExtractor:
    """从视频文件提取音频"""

    def __init__(
        self,
        audio_dir: str,
        ffmpeg_path: Optional[str] = None,
        sample_rate: int = 16000,
        channels: int = 1,
        output_format: str = "wav",
    ):
        self.audio_dir = audio_dir
        self.sample_rate = sample_rate
        self.channels = channels
        self.output_format = output_format
        os.makedirs(audio_dir, exist_ok=True)

        # 确定 ffmpeg 路径
        self.ffmpeg = ffmpeg_path or shutil.which("ffmpeg") or "ffmpeg"

        if not self._check_ffmpeg():
            logger.error(
                "ffmpeg 未找到！请安装 ffmpeg:\n"
                "  Windows: choco install ffmpeg 或 https://ffmpeg.org/download.html"
            )

    def _check_ffmpeg(self) -> bool:
        """验证 ffmpeg 是否可用"""
        try:
            result = subprocess.run(
                [self.ffmpeg, "-version"],
                capture_output=True,
                timeout=10,
            )
            if result.returncode == 0:
                version_line = result.stdout.decode("utf-8", errors="replace").split("\n")[0]
                logger.info(f"ffmpeg: {version_line[:80]}")
                return True
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass
        return False

    def extract_audio(self, video_path: str, video_id: str = "") -> Optional[str]:
        """
        从视频中提取音频

        Args:
            video_path: 视频文件路径
            video_id: 视频ID（用于命名输出文件）

        Returns:
            音频文件路径，失败返回 None
        """
        if not os.path.exists(video_path):
            logger.warning(f"视频文件不存在: {video_path}")
            return None

        # 生成输出文件名 — 用 video_id 避免 Windows 路径过长
        safe_name = video_id or os.path.splitext(os.path.basename(video_path))[0]
        # 截断以防万一
        safe_name = safe_name[:40] if safe_name else "audio"
        output_path = os.path.join(
            self.audio_dir, f"{safe_name}.{self.output_format}"
        )

        # 如果已存在则跳过
        if os.path.exists(output_path):
            logger.debug(f"跳过已有音频: {safe_name}")
            return output_path

        # ffmpeg 命令
        # -i: 输入文件
        # -vn: 不处理视频流
        # -acodec pcm_s16le: WAV 格式编码
        # -ar: 采样率 (Whisper 推荐 16000)
        # -ac: 声道数 (Whisper 推荐单声道)
        # -y: 覆盖已存在文件
        cmd = [
            self.ffmpeg,
            "-i", video_path,
            "-vn",  # 不要视频流
            "-acodec", "pcm_s16le",
            "-ar", str(self.sample_rate),
            "-ac", str(self.channels),
            "-y",
            output_path,
        ]

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                timeout=120,
            )
            if result.returncode == 0 and os.path.exists(output_path):
                size_kb = os.path.getsize(output_path) / 1024
                logger.debug(f"音频提取成功: {safe_name} ({size_kb:.1f} KB)")
                return output_path
            else:
                stderr_full = result.stderr.decode("utf-8", errors="replace") if result.stderr else ""
                # 跳过 ffmpeg 版本头，只看真正的错误
                lines = stderr_full.split("\n")
                error_lines = [
                    l for l in lines
                    if l.strip() and not any(
                        l.strip().startswith(prefix) for prefix in (
                            "ffmpeg version", "Copyright", "built with",
                            "configuration:", "  lib"
                        )
                    )
                ]
                error_msg = "\n".join(error_lines[-10:])  # 最后 10 行是真正的错误
                if not error_msg:
                    error_msg = stderr_full[-500:]
                logger.warning(
                    f"ffmpeg 提取失败: {os.path.basename(video_path)}\n"
                    f"  stderr: {error_msg[:400]}"
                )
                # 同时检查文件大小
                file_size = os.path.getsize(video_path)
                if file_size < 10000:
                    logger.warning(f"  文件异常小 ({file_size} bytes)，可能下载不完整")
        except subprocess.TimeoutExpired:
            logger.warning(f"ffmpeg 超时: {video_path}")
        except Exception as e:
            logger.warning(f"ffmpeg 异常: {e}", exc_info=True)

        return None

    def extract_batch(
        self, videos: list[dict], max_workers: int = 2
    ) -> tuple[list[dict], list[dict]]:
        """
        批量提取音频

        Args:
            videos: 视频信息列表（需含 video_path 字段）
            max_workers: 最大并行数（ffmpeg 本身是多线程的，并行太多反而慢）

        Returns:
            (成功列表, 失败列表)
        """
        success = []
        failed = []
        total = len(videos)
        completed = 0

        print(f"\n{'='*60}")
        print(f"🔊 开始提取 {total} 个音频")
        print(f"{'='*60}\n")

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {}

            for video in videos:
                if "video_path" not in video:
                    video["audio_path"] = None
                    failed.append(video)
                    continue

                future = executor.submit(
                    self.extract_audio,
                    video["video_path"],
                    video.get("video_id", ""),
                )
                futures[future] = video

            for future in as_completed(futures):
                video = futures[future]
                completed += 1

                try:
                    result = future.result(timeout=120)
                    if result:
                        video["audio_path"] = result
                        success.append(video)
                        print(f"  [{completed}/{total}] ✅ {video.get('title', '')[:40]}")
                    else:
                        video["audio_path"] = None
                        failed.append(video)
                        print(f"  [{completed}/{total}] ❌ {video.get('title', '')[:40]}")
                except Exception as e:
                    video["audio_path"] = None
                    failed.append(video)
                    logger.error(f"提取异常: {e}")
                    print(f"  [{completed}/{total}] ❌ {video.get('title', '')[:40]}")

        print(f"\n📊 音频提取完成: 成功 {len(success)} / 失败 {len(failed)}")
        return success, failed

    @staticmethod
    def _safe_filename(name: str) -> str:
        """清理文件名"""
        illegal = r'[<>:"/\\|?*\x00-\x1f]'
        import re
        safe = re.sub(illegal, "_", name).strip(". ")
        return safe or "untitled"
