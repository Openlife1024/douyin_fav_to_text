"""
存储模块 - 将转写结果保存为 Markdown 文件

支持按收藏夹分组，每个视频生成独立文件。
"""

import os
import json
import logging
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)


class MarkdownStorage:
    """将转写结果保存为结构化的 Markdown 文件"""

    def __init__(self, output_dir: str, group_by_folder: bool = True):
        self.output_dir = output_dir
        self.group_by_folder = group_by_folder
        os.makedirs(output_dir, exist_ok=True)

    def save_video(self, video_info: dict) -> Optional[str]:
        """
        保存单个视频的转写结果

        Args:
            video_info: 完整的视频信息（含 transcription 字段）

        Returns:
            保存的文件路径
        """
        title = video_info.get("title", "未命名视频")
        author = video_info.get("author", "未知作者")
        share_url = video_info.get("share_url", "")
        folder = video_info.get("folder", "默认收藏夹")
        transcription = video_info.get("transcription", {})

        if not transcription:
            logger.warning(f"无转写内容: {title[:40]}")
            return None

        # 确定输出路径
        if self.group_by_folder:
            safe_folder = self._safe_path(folder)
            target_dir = os.path.join(self.output_dir, safe_folder)
        else:
            target_dir = self.output_dir

        os.makedirs(target_dir, exist_ok=True)

        # 生成文件名
        safe_title = self._safe_path(title)[:60]
        file_path = os.path.join(target_dir, f"{safe_title}.md")

        # 处理重名
        file_path = self._resolve_conflict(file_path)

        # 构建 Markdown 内容
        content = self._build_markdown(video_info)

        with open(file_path, "w", encoding="utf-8") as f:
            f.write(content)

        logger.info(f"已保存: {os.path.relpath(file_path, self.output_dir)}")
        return file_path

    def save_batch(self, videos: list[dict]) -> list[str]:
        """
        批量保存转写结果

        Returns:
            保存的文件路径列表
        """
        files = []
        total = len([v for v in videos if v.get("transcription")])
        completed = 0

        print(f"\n{'='*60}")
        print(f"💾 保存转写结果")
        print(f"{'='*60}\n")

        for video in videos:
            if not video.get("transcription"):
                continue

            completed += 1
            file_path = self.save_video(video)
            if file_path:
                files.append(file_path)
                print(f"  [{completed}/{total}] 💾 {os.path.basename(file_path)}")

        print(f"\n📊 已保存 {len(files)} 个文件到: {self.output_dir}")
        return files

    def save_summary(self, videos: list[dict]):
        """生成总体摘要索引"""
        # 按收藏夹分组统计
        folders = {}
        for v in videos:
            folder = v.get("folder", "默认收藏夹")
            if folder not in folders:
                folders[folder] = []
            folders[folder].append(v)

        lines = [
            "# 抖音收藏视频转文字 - 索引",
            "",
            f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            f"总计: {len(videos)} 个视频",
            "",
        ]

        for folder_name, folder_videos in sorted(folders.items()):
            lines.append(f"## {folder_name} ({len(folder_videos)} 个)")
            lines.append("")
            for v in folder_videos:
                title = v.get("title", "未命名")
                author = v.get("author", "未知")
                lines.append(f"- **{title}** — {author}")
            lines.append("")

        lines.append("---")
        lines.append(f"*由抖音收藏视频转文字工具自动生成*")

        index_path = os.path.join(self.output_dir, "INDEX.md")
        index_path = self._resolve_conflict(index_path)

        with open(index_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))

        logger.info(f"索引已保存: {index_path}")

    def _build_markdown(self, video_info: dict) -> str:
        """构建单个视频的 Markdown 内容"""
        title = video_info.get("title", "未命名视频")
        author = video_info.get("author", "未知作者")
        share_url = video_info.get("share_url", "")
        folder = video_info.get("folder", "默认收藏夹")
        transcription = video_info.get("transcription", {})

        publish_time = video_info.get("publish_time")
        favorite_time = video_info.get("favorite_time")
        duration = video_info.get("duration")

        lines = [
            f"# {title}",
            "",
            "| 属性 | 值 |",
            "|------|-----|",
            f"| 作者 | {author} |",
        ]

        if share_url:
            lines.append(f"| 原文链接 | [{share_url}]({share_url}) |")
        if publish_time:
            pt = self._format_timestamp(publish_time)
            lines.append(f"| 发布时间 | {pt} |")
        if favorite_time:
            ft = self._format_timestamp(favorite_time)
            lines.append(f"| 收藏时间 | {ft} |")
        if folder:
            lines.append(f"| 收藏夹 | {folder} |")
        if duration:
            lines.append(f"| 视频时长 | {int(duration)} 秒 |")

        # 处理时间
        proc_time = transcription.get("processing_time", 0)
        audio_dur = transcription.get("duration", 0)
        if proc_time:
            speed = audio_dur / proc_time if proc_time > 0 else 0
            lines.append(f"| 转写速度 | {speed:.1f}x |")

        lines.extend([
            "",
            "---",
            "",
            "## 转写内容",
            "",
        ])

        # 输出转写文本，带时间戳
        segments = transcription.get("segments", [])
        if segments:
            for seg in segments:
                start = seg.get("start", 0)
                end = seg.get("end", 0)
                text = seg.get("text", "")
                timestamp = f"[{self._format_time(start)} → {self._format_time(end)}]"
                lines.append(f"{timestamp} {text}")
                lines.append("")
        else:
            # 无分段时输出全文
            full_text = transcription.get("text", "")
            lines.append(full_text)

        lines.extend([
            "",
            "---",
            "",
            f"*转写引擎: faster-whisper ({video_info.get('_model', 'N/A')})*",
            f"*生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*",
        ])

        return "\n".join(lines)

    @staticmethod
    def _format_timestamp(ts) -> str:
        """格式化 Unix 时间戳"""
        if isinstance(ts, (int, float)):
            try:
                return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
            except (ValueError, OSError):
                return str(ts)
        return str(ts)

    @staticmethod
    def _format_time(seconds: float) -> str:
        """格式化秒数为 HH:MM:SS"""
        m, s = divmod(int(seconds), 60)
        h, m = divmod(m, 60)
        if h > 0:
            return f"{h:02d}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"

    @staticmethod
    def _safe_path(name: str) -> str:
        """清理路径中的非法字符"""
        import re
        illegal = r'[<>:"/\\|?*]'
        safe = re.sub(illegal, "_", name).strip(". ")
        return safe or "untitled"

    @staticmethod
    def _resolve_conflict(file_path: str) -> str:
        """处理文件名冲突，添加序号后缀"""
        if not os.path.exists(file_path):
            return file_path
        base, ext = os.path.splitext(file_path)
        counter = 1
        while os.path.exists(f"{base}_{counter}{ext}"):
            counter += 1
        return f"{base}_{counter}{ext}"
