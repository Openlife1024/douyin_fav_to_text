"""
语音转文字模块 - 基于 faster-whisper + GPU 加速

faster-whisper 是 OpenAI Whisper 的 CTranslate2 重实现，GPU 推理速度提升 4 倍。
"""

import os
import time
import logging
import json
from typing import Optional
from concurrent.futures import ThreadPoolExecutor, as_completed

logger = logging.getLogger(__name__)


class WhisperTranscriber:
    """使用 faster-whisper 进行语音转文字"""

    def __init__(
        self,
        model_size: str = "medium",
        device: str = "cuda",
        compute_type: str = "float16",
        language: str = "zh",
        audio_dir: str = None,
    ):
        """
        Args:
            model_size: 模型大小 ("tiny", "base", "small", "medium", "large-v2", "large-v3")
            device: "cuda" 或 "cpu"
            compute_type: "float16", "int8_float16", "int8"
            language: 语言代码，"zh" 表示中文
            audio_dir: 音频文件目录
        """
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.language = language
        self.audio_dir = audio_dir
        self._model = None

    def load_model(self):
        """加载 Whisper 模型（延迟加载）"""
        if self._model is not None:
            return self._model

        try:
            from faster_whisper import WhisperModel
        except ImportError:
            logger.error(
                "faster-whisper 未安装。请运行:\n"
                "  pip install faster-whisper"
            )
            return None

        logger.info(
            f"正在加载 Whisper 模型: {self.model_size} "
            f"(device={self.device}, compute_type={self.compute_type})"
        )

        try:
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
                num_workers=2,
            )
            logger.info("模型加载成功")
        except Exception as e:
            logger.warning(f"GPU 模式加载失败: {e}，尝试 CPU 模式")
            self.device = "cpu"
            self.compute_type = "int8"
            self._model = WhisperModel(
                self.model_size,
                device="cpu",
                compute_type="int8",
                num_workers=2,
            )
            logger.info("CPU 模型加载成功")

        return self._model

    def transcribe(self, audio_path: str, video_title: str = "") -> Optional[dict]:
        """
        转写单个音频文件

        Args:
            audio_path: 音频文件路径
            video_title: 视频标题（用于日志）

        Returns:
            {"text": "全文", "segments": [{"start": 0.0, "end": 1.5, "text": "..."}]}
        """
        if not os.path.exists(audio_path):
            logger.warning(f"音频文件不存在: {audio_path}")
            return None

        model = self.load_model()
        if model is None:
            return None

        try:
            start_time = time.time()

            segments_result, info = model.transcribe(
                audio_path,
                language=self.language,
                beam_size=5,
                vad_filter=True,
                vad_parameters=dict(
                    min_silence_duration_ms=500,
                ),
            )

            segments = []
            full_text_parts = []

            for segment in segments_result:
                segments.append({
                    "start": round(segment.start, 2),
                    "end": round(segment.end, 2),
                    "text": segment.text.strip(),
                })
                full_text_parts.append(segment.text.strip())

            full_text = "".join(full_text_parts)
            elapsed = time.time() - start_time

            audio_duration = info.duration
            speed = audio_duration / elapsed if elapsed > 0 else 0

            logger.info(
                f"转写完成: {video_title[:30]} | "
                f"音频 {audio_duration:.0f}s → 转写 {elapsed:.1f}s "
                f"(速度 {speed:.1f}x)"
            )

            return {
                "text": full_text,
                "segments": segments,
                "language": info.language,
                "duration": audio_duration,
                "processing_time": elapsed,
            }

        except Exception as e:
            logger.error(f"转写失败: {video_title[:30]} - {e}")
            return None

    def transcribe_batch(self, videos: list[dict]) -> tuple[list[dict], list[dict]]:
        """
        批量转写（逐个执行，避免 GPU 显存溢出）

        Args:
            videos: 视频信息列表（需含 audio_path 字段）

        Returns:
            (成功列表, 失败列表)
        """
        success = []
        failed = []
        total = len([v for v in videos if v.get("audio_path")])
        completed = 0

        print(f"\n{'='*60}")
        print(f"🎙️ 开始语音转文字（模型: {self.model_size}, GPU: {self.device}）")
        print(f"{'='*60}\n")

        # 预加载模型
        self.load_model()

        for video in videos:
            if not video.get("audio_path"):
                video["transcription"] = None
                failed.append(video)
                continue

            completed += 1
            title = video.get("title", "")[:40]
            print(f"  [{completed}/{total}] 🎙️ {title}")

            result = self.transcribe(
                video["audio_path"],
                video.get("title", ""),
            )

            if result:
                video["transcription"] = result
                success.append(video)
                text_preview = result["text"][:60].replace("\n", " ")
                print(f"         → {text_preview}...")
            else:
                video["transcription"] = None
                failed.append(video)
                print(f"         → ❌ 转写失败")

        print(f"\n📊 转写完成: 成功 {len(success)} / 失败 {len(failed)}")
        return success, failed
