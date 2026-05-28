"""
数据解析模块 - 解析抖音导出的收藏数据

支持格式：
1. 抖音官方个人数据下载的 ZIP 包（内含 JSON 文件）
2. 直接指定 JSON 文件或目录
"""

import json
import zipfile
import os
import re
import logging
from typing import Optional
from pathlib import Path

logger = logging.getLogger(__name__)


class DouyinDataParser:
    """解析抖音导出的收藏数据，提取视频信息列表"""

    # 常见的分享链接模式
    SHARE_URL_PATTERNS = [
        r'https?://v\.douyin\.com/\w+',
        r'https?://www\.douyin\.com/video/(\d+)',
        r'https?://www\.douyin\.com/user/\w+\?modal_id=(\d+)',
    ]

    # 可能的字段名映射（抖音导出数据格式可能变化）
    FIELD_MAPPINGS = {
        # 视频标题
        "title": ["title", "desc", "description", "aweme_desc", "share_desc", "video_title"],
        # 作者
        "author": ["author", "nickname", "author_name", "author_nickname", "user_name"],
        # 分享链接
        "share_url": ["share_url", "share_link", "video_url", "aweme_url", "link", "url"],
        # 视频ID
        "video_id": ["aweme_id", "video_id", "vid", "id", "item_id"],
        # 发布时间
        "publish_time": ["create_time", "publish_time", "release_time", "time", "timestamp"],
        # 收藏时间
        "favorite_time": ["favorite_time", "collect_time", "save_time", "add_time"],
        # 收藏夹名称
        "folder": ["folder", "folder_name", "collection", "category", "list_name"],
        # 视频时长
        "duration": ["duration", "video_duration", "length"],
        # 点赞数
        "digg_count": ["digg_count", "like_count", "like_num", "favorite_count"],
    }

    def __init__(self, source_path: str):
        """
        Args:
            source_path: 抖音导出的 ZIP 文件路径，或解压后的 JSON/目录路径
        """
        self.source_path = source_path
        self.videos = []

    def _extract_field(self, obj: dict, field_group: str) -> Optional[str]:
        """从 JSON 对象中按字段映射提取值"""
        candidates = self.FIELD_MAPPINGS.get(field_group, [])
        for candidate in candidates:
            # 支持嵌套字段，如 "author.nickname"
            value = obj
            for part in candidate.split("."):
                if isinstance(value, dict):
                    value = value.get(part)
                else:
                    value = None
                    break
            if value:
                # 时间戳可能是毫秒或秒
                if field_group in ("publish_time", "favorite_time"):
                    if isinstance(value, (int, float)):
                        if value > 1e12:
                            value = value / 1000
                return value
        return None

    def _find_video_link(self, obj: dict) -> Optional[str]:
        """递归搜索对象中所有可能的视频链接"""
        if isinstance(obj, str):
            for pattern in self.SHARE_URL_PATTERNS:
                match = re.search(pattern, obj)
                if match:
                    return match.group(0)
            return None
        elif isinstance(obj, dict):
            for v in obj.values():
                result = self._find_video_link(v)
                if result:
                    return result
        elif isinstance(obj, list):
            for item in obj:
                result = self._find_video_link(item)
                if result:
                    return result
        return None

    def _pretty_print_structure(self, obj, prefix="", max_depth=3, depth=0):
        """打印 JSON 结构以便用户了解数据格式"""
        if depth > max_depth:
            return
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, (dict, list)):
                    print(f"{prefix}  {k}: {type(v).__name__}")
                    self._pretty_print_structure(v, prefix + "    ", max_depth, depth + 1)
                else:
                    val_str = str(v)[:80]
                    print(f"{prefix}  {k}: {val_str}")
        elif isinstance(obj, list) and len(obj) > 0:
            print(f"{prefix}  [list of {len(obj)} items]")
            self._pretty_print_structure(obj[0], prefix + "    ", max_depth, depth + 1)

    def parse(self, auto_explore=True) -> list[dict]:
        """
        解析数据，返回视频信息列表

        Returns:
            list[dict]: 每个元素包含 title, author, share_url, video_id 等信息
        """
        json_files = self._find_json_files()

        if not json_files:
            logger.error("未找到任何 JSON 数据文件")
            print("\n❌ 未找到 JSON 文件。请检查:")
            print("  1. DATA_EXPORT_ZIP 路径是否正确")
            print("  2. ZIP 文件是否完整（重新从抖音下载）")
            return []

        all_videos = []

        for jf in json_files:
            logger.info(f"正在解析: {jf}")
            try:
                with open(jf, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (json.JSONDecodeError, UnicodeDecodeError) as e:
                logger.warning(f"解析 {jf} 失败: {e}")
                continue

            # 尝试从不同结构中找到视频列表
            video_list = self._find_video_list(data)

            if not video_list and auto_explore:
                print(f"\n⚠️ 未能自动识别 {os.path.basename(jf)} 的数据结构")
                print("文件顶层结构预览：")
                self._pretty_print_structure(data)
                print("\n请告知视频列表在哪个字段下（如 data.favorite_list），我来适配。\n")

            for item in video_list:
                video_info = {
                    "title": str(self._extract_field(item, "title") or ""),
                    "author": str(self._extract_field(item, "author") or ""),
                    "share_url": str(self._extract_field(item, "share_url") or ""),
                    "video_id": str(self._extract_field(item, "video_id") or ""),
                    "publish_time": self._extract_field(item, "publish_time"),
                    "favorite_time": self._extract_field(item, "favorite_time"),
                    "folder": str(self._extract_field(item, "folder") or "默认收藏夹"),
                    "duration": self._extract_field(item, "duration"),
                    "source_file": os.path.basename(jf),
                }

                # 如果没找到 share_url，尝试递归搜索
                if not video_info["share_url"]:
                    found_link = self._find_video_link(item)
                    if found_link:
                        video_info["share_url"] = found_link

                # 只有有链接或 ID 的记录才保留
                if video_info["share_url"] or video_info["video_id"]:
                    all_videos.append(video_info)

        self.videos = all_videos
        logger.info(f"共解析到 {len(all_videos)} 个收藏视频")

        # 统计收藏夹
        folders = set(v["folder"] for v in all_videos)
        if len(folders) > 1:
            print(f"\n📂 发现 {len(folders)} 个收藏夹:")
            for f_name in sorted(folders):
                count = sum(1 for v in all_videos if v["folder"] == f_name)
                print(f"   • {f_name}: {count} 个视频")

        return all_videos

    def _find_json_files(self) -> list[str]:
        """查找所有 JSON 文件"""
        source = self.source_path

        if not os.path.exists(source):
            logger.error(f"路径不存在: {source}")
            return []

        # 如果是 ZIP 文件，先解压
        if source.endswith(".zip"):
            return self._extract_zip(source)

        # 如果是 JSON 文件，直接返回
        if source.endswith(".json"):
            return [source]

        # 如果是目录，递归查找所有 JSON 文件
        if os.path.isdir(source):
            json_files = []
            for root, _, files in os.walk(source):
                for f in files:
                    if f.endswith(".json"):
                        json_files.append(os.path.join(root, f))
            return json_files

        return []

    def _extract_zip(self, zip_path: str) -> list[str]:
        """解压 ZIP 并返回 JSON 文件列表"""
        import config

        extract_dir = config.DATA_DIR
        os.makedirs(extract_dir, exist_ok=True)

        logger.info(f"正在解压: {zip_path} → {extract_dir}")
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)

        json_files = []
        for root, _, files in os.walk(extract_dir):
            for f in files:
                if f.endswith(".json"):
                    json_files.append(os.path.join(root, f))

        logger.info(f"解压完成，找到 {len(json_files)} 个 JSON 文件")
        return json_files

    def _find_video_list(self, data) -> list:
        """在 JSON 数据中查找视频列表"""
        if isinstance(data, list):
            return data
        if not isinstance(data, dict):
            return []

        # 常见字段名
        list_candidates = [
            "favorite_videos", "favorite_list", "video_list", "aweme_list",
            "favorites", "collection", "data", "list", "items",
            "favorite_video_list", "video_items",
        ]

        for key in list_candidates:
            if key in data and isinstance(data[key], list):
                return data[key]

        # 尝试更深层搜索
        for key, value in data.items():
            if isinstance(value, list) and len(value) > 0:
                if isinstance(value[0], dict):
                    return value
            if isinstance(value, dict):
                result = self._find_video_list(value)
                if result:
                    return result

        return []

    def get_share_urls(self) -> list[str]:
        """获取所有视频的分享链接列表"""
        return [v["share_url"] for v in self.videos if v["share_url"]]

    def print_summary(self):
        """打印解析结果摘要"""
        if not self.videos:
            print("暂无数据")
            return

        print(f"\n{'='*60}")
        print(f"📊 解析结果摘要")
        print(f"{'='*60}")
        print(f"  总视频数: {len(self.videos)}")
        print(f"  有分享链接: {sum(1 for v in self.videos if v['share_url'])}")
        print(f"  有视频ID: {sum(1 for v in self.videos if v['video_id'])}")

        # 显示前 5 个示例
        print(f"\n  示例（前5个）:")
        for i, v in enumerate(self.videos[:5], 1):
            title = v.get("title", "无标题")[:40]
            author = v.get("author", "未知作者")
            print(f"  {i}. [{author}] {title}")
        print(f"{'='*60}\n")
