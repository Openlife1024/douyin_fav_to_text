# 抖音收藏视频转文字工具 - 快速指南

## 环境准备

### 1. 安装 ffmpeg

```powershell
winget install ffmpeg
```

其他方式: https://ffmpeg.org/download.html 或 `choco install ffmpeg`

### 2. Python 依赖已安装

依赖已安装到 managed Python 3.13.12，无需额外操作。

---

## 推荐方式：网页抓取模式（无需抖音数据导出）

### 第一步：获取 Cookie

1. Chrome/Edge 安装 **Cookie-Editor** 或 **EditThisCookie** 插件
2. 打开 https://www.douyin.com 并**登录**
3. 点击插件图标 → **Export** → 保存为 `cookies.json`
4. 将 `cookies.json` 放到本目录

### 第二步：验证 Cookie

```powershell
cd C:\Users\Ling\WorkBuddy\Claw\douyin_fav_to_text
python main.py --crawl --cookies cookies.json --verify-only
```

看到 `✅ Cookie 有效` 即可继续。

### 第三步：运行

```powershell
# 完整运行（抓取 + 下载 + 转写 + 保存）
python main.py --crawl --cookies cookies.json

# 先抓取 50 个试试
python main.py --crawl --cookies cookies.json --max-videos 50

# 只要抓取不要转写
python main.py --crawl --cookies cookies.json --skip-transcribe

# 使用更大模型（更准确）
python main.py --crawl --cookies cookies.json --model large-v3
```

---

## 备用方式：数据导出模式

> 注意：最新版抖音（2026.05）的数据下载功能已不再包含收藏数据，此模式可能无法使用。

```powershell
# 查看导出数据结构
python main.py --parse-only --zip 导出文件.zip

# 完整运行
python main.py --zip 导出文件.zip
```

---

## 输出结构

```
output/
├── INDEX.md                  # 总索引
├── 默认收藏夹/
│   ├── 视频标题1.md
│   └── 视频标题2.md
└── ...
```

每个 Markdown 文件包含：
- 视频元数据（作者、链接、发布时间等）
- 带时间戳的语音转写全文

---

## 断点续传

中途中断，重新运行相同命令即可自动跳过已处理内容。进度保存在 `progress.json`。

---

## 参数说明

| 参数 | 说明 | 默认值 |
|------|------|--------|
| `--crawl` | 启用网页抓取模式 | - |
| `--cookies` | Cookie 文件路径（JSON） | - |
| `--verify-only` | 仅验证 Cookie | - |
| `--max-videos` | 最多抓取视频数 | 0（全部） |
| `--zip` | 抖音导出 ZIP 路径 | - |
| `--dir` | 已解压数据目录 | - |
| `--parse-only` | 仅解析数据结构 | - |
| `--skip-download` | 跳过下载 | - |
| `--skip-extract` | 跳过音频提取 | - |
| `--skip-transcribe` | 跳过语音转文字 | - |
| `--model` | Whisper 模型 | medium |
| `--concurrent` | 下载并发数 | 3 |
| `--output` | 输出目录 | ./output |
| `--cookie-guide` | 显示 Cookie 获取教程 | - |
