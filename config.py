"""
抖音收藏视频转文字 - 配置文件
"""

import os

# ============================================================
# 路径配置
# ============================================================
# 抖音导出的 ZIP 文件路径（从个人数据下载获取）
DATA_EXPORT_ZIP = os.path.expanduser("~/Downloads/douyin_export.zip")

# 数据解压后存放的临时目录
DATA_DIR = os.path.join(os.path.dirname(__file__), "data")

# 视频下载存放目录
VIDEO_DIR = os.path.join(os.path.dirname(__file__), "videos")

# 音频提取存放目录
AUDIO_DIR = os.path.join(os.path.dirname(__file__), "audio")

# 最终文字输出目录
OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "output")

# ============================================================
# 下载配置
# ============================================================
# 下载并发数
MAX_CONCURRENT_DOWNLOADS = 3

# 下载重试次数
MAX_RETRIES = 3

# 下载超时（秒）
DOWNLOAD_TIMEOUT = 120

# 请求间隔（秒），避免被限流
REQUEST_INTERVAL = 2

# 如果已有视频文件，是否跳过下载
SKIP_EXISTING_VIDEOS = True

# ============================================================
# 浏览器 Cookie 配置（用于下载需要登录的视频）
# ============================================================
# 从浏览器导出 cookie 文件路径
# 可以用浏览器插件导出（如 EditThisCookie 导出 JSON 格式）
COOKIE_FILE = os.path.join(os.path.dirname(__file__), "cookies.txt")

# ============================================================
# 语音识别配置
# ============================================================
# faster-whisper 模型大小
# 可选: "tiny", "base", "small", "medium", "large-v2", "large-v3"
# 中文推荐 medium 或 large-v3，GPU 16G显存可用 large-v3
WHISPER_MODEL = "medium"

# 识别语言
WHISPER_LANGUAGE = "zh"

# GPU 计算精度
# float16: 更快，需 GPU 支持
# int8_float16: 显存不足时的折中选择
WHISPER_COMPUTE_TYPE = "float16"

# 设备: "cuda" 或 "cpu"
WHISPER_DEVICE = "cuda"

# 已转写的音频是否跳过
SKIP_EXISTING_TRANSCRIPTIONS = True

# ============================================================
# ffmpeg 配置
# ============================================================
# ffmpeg 可执行文件路径，None 表示使用系统 PATH 中的
FFMPEG_PATH = None

# 提取音频格式: wav（Whisper 最佳格式）或 mp3
AUDIO_FORMAT = "wav"
AUDIO_SAMPLE_RATE = 16000  # Whisper 最佳采样率
AUDIO_CHANNELS = 1  # 单声道

# ============================================================
# 存储配置
# ============================================================
# 按收藏夹分组存储
GROUP_BY_FOLDER = True

# 每个视频生成独立 Markdown 文件
ONE_FILE_PER_VIDEO = True

# ============================================================
# 进度文件（断点续传）
# ============================================================
PROGRESS_FILE = os.path.join(os.path.dirname(__file__), "progress.json")
