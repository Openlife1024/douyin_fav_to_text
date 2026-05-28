"""
Playwright 浏览器抓取模块 - 通过真实 Chrome 浏览器获取抖音收藏列表

原理：
  抖音 API 需要浏览器端 JavaScript 生成的动态签名 (x-bogus/_signature)。
  纯 HTTP 请求无法模拟，但 Playwright 运行的是真实 Chromium 浏览器，
  JS 签名自然生成，配合用户 Cookie 即可正常调用 API。

使用方式：
  python main.py --crawl-browser --cookies cookies.json
"""

import json
import logging
import asyncio
import os
import time
from typing import Optional

logger = logging.getLogger(__name__)


class PlaywrightCrawler:
    """使用 Playwright 浏览器抓取抖音收藏"""

    def __init__(self, cookie_file: str):
        self.cookie_file = cookie_file
        self.cookies_data = self._load_cookies()
        self.videos = []

    def _load_cookies(self) -> list[dict]:
        """加载 Cookie 文件"""
        with open(self.cookie_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return [{"name": k, "value": v} for k, v in data.items()]
        return data

    def fetch_favorites(self, headless: bool = True, max_videos: int = 0) -> list[dict]:
        """
        启动浏览器，抓取收藏列表

        Args:
            headless: 是否无头模式（False 可看到浏览器操作）
            max_videos: 最大视频数，0 表示不限
        """
        return asyncio.run(self._async_fetch(headless, max_videos))

    async def _async_fetch(self, headless: bool, max_videos: int) -> list[dict]:
        """异步抓取主流程"""
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            logger.error("playwright 未安装: pip install playwright && playwright install chromium")
            return []

        collected_videos = []
        api_responses = []

        async with async_playwright() as p:
            # 启动浏览器
            browser = await p.chromium.launch(
                headless=headless,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                ],
            )

            context = await browser.new_context(
                viewport={"width": 1280, "height": 800},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/125.0.0.0 Safari/537.36"
                ),
            )

            # 注入 Cookie
            await context.add_cookies([
                {
                    "name": c["name"],
                    "value": c.get("value", ""),
                    "domain": ".douyin.com",
                    "path": c.get("path", "/"),
                }
                for c in self.cookies_data
                if c.get("domain", "").endswith("douyin.com")
                   or c.get("name") in ("sessionid", "sessionid_ss", "passport_csrf_token")
            ])

            page = await context.new_page()

            # 拦截 API 响应
            async def handle_response(response):
                url = response.url
                if "aweme/v1/web/favorite/list" in url or "listcollection" in url:
                    try:
                        data = await response.json()
                        api_responses.append(data)
                    except Exception:
                        pass

            page.on("response", handle_response)

            # 访问收藏页面
            print("\n🌐 正在打开抖音收藏页...")
            try:
                await page.goto(
                    "https://www.douyin.com/user/self?from_page=collect&showTab=favorite_collection",
                    wait_until="networkidle",
                    timeout=30000,
                )
            except Exception as e:
                logger.warning(f"页面加载超时（继续尝试）: {e}")

            await asyncio.sleep(2)

            # 检查是否需要登录
            page_title = await page.title()
            if "登录" in page_title:
                print("\n⚠️ 需要登录！请在浏览器中手动登录，然后按 Enter 继续...")
                # 切换到非无头模式需要重启
                await browser.close()
                return await self._manual_login_fetch(max_videos)

            # 等待收藏列表加载
            print("⏳ 等待收藏列表数据...")

            # 滚动加载更多
            scroll_attempts = 0
            max_scrolls = 200
            last_count = 0
            no_change_count = 0

            while scroll_attempts < max_scrolls:
                # 检查收集到的数据
                all_videos = []
                for resp_data in api_responses:
                    aweme_list = resp_data.get("aweme_list", [])
                    for aweme in aweme_list:
                        video_info = self._parse_aweme(aweme)
                        if video_info:
                            all_videos.append(video_info)

                current_count = len(all_videos)
                if current_count != last_count:
                    print(f"  已收集: {current_count} 个视频")
                    last_count = current_count
                    no_change_count = 0
                else:
                    no_change_count += 1

                # 达到目标或连续无变化则退出
                if max_videos > 0 and current_count >= max_videos:
                    print(f"  已达到目标数量 {max_videos}")
                    break

                if no_change_count >= 10:
                    print(f"  连续 {no_change_count} 次无新数据，已加载完毕")
                    break

                # 滚动页面
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await asyncio.sleep(2)

                # 点击"加载更多"按钮（如果有）
                try:
                    load_more = await page.query_selector("text=加载更多")
                    if load_more:
                        await load_more.click()
                        await asyncio.sleep(1)
                except Exception:
                    pass

                scroll_attempts += 1

                # 每 10 次滚动显示进度
                if scroll_attempts % 10 == 0:
                    print(f"  滚动中... ({scroll_attempts}/{max_scrolls})")

            # 最终收集
            all_videos = {}
            for resp_data in api_responses:
                aweme_list = resp_data.get("aweme_list", [])
                for aweme in aweme_list:
                    video_info = self._parse_aweme(aweme)
                    if video_info and video_info["video_id"]:
                        all_videos[video_info["video_id"]] = video_info

            collected_videos = list(all_videos.values())

            # 应用 max_videos 限制
            if max_videos > 0 and len(collected_videos) > max_videos:
                collected_videos = collected_videos[:max_videos]

            # 按收藏时间排序（最新的在前）
            collected_videos.sort(
                key=lambda v: v.get("publish_time", 0) or 0,
                reverse=True,
            )

            await browser.close()

        self.videos = collected_videos
        logger.info(f"共抓取 {len(collected_videos)} 个收藏视频")
        return collected_videos

    async def _manual_login_fetch(self, max_videos: int) -> list[dict]:
        """手动登录后抓取"""
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            return []

        async with async_playwright() as p:
            # 非无头模式，用户手动登录
            browser = await p.chromium.launch(
                headless=False,
                args=["--disable-blink-features=AutomationControlled"],
            )

            context = await browser.new_context(
                viewport={"width": 1280, "height": 800},
            )

            page = await context.new_page()

            api_responses = []

            async def handle_response(response):
                url = response.url
                if "aweme/v1/web/favorite/list" in url:
                    try:
                        data = await response.json()
                        api_responses.append(data)
                    except Exception:
                        pass

            page.on("response", handle_response)

            await page.goto(
                "https://www.douyin.com/user/self?from_page=collect&showTab=favorite_collection",
                wait_until="domcontentloaded",
            )

            print("\n请在打开的浏览器窗口中登录抖音...")
            print("登录后浏览器会自动抓取收藏数据")
            print("等待 60 秒或直到页面加载完成...")

            await asyncio.sleep(5)

            # 等待用户登录
            for i in range(30):
                title = await page.title()
                if "登录" not in title:
                    print(f"\n✅ 已登录！开始抓取收藏数据...")
                    break
                await asyncio.sleep(2)

            # 滚动加载
            for i in range(100):
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await asyncio.sleep(1.5)
                collected = sum(
                    len(r.get("aweme_list", [])) for r in api_responses
                )
                if i % 10 == 0:
                    print(f"  已收集约 {collected} 个视频...")
                if max_videos > 0 and collected >= max_videos:
                    break

            all_videos = {}
            for resp_data in api_responses:
                for aweme in resp_data.get("aweme_list", []):
                    vi = self._parse_aweme(aweme)
                    if vi and vi["video_id"]:
                        all_videos[vi["video_id"]] = vi

            collected = list(all_videos.values())
            await browser.close()

            self.videos = collected
            return collected

    def _parse_aweme(self, aweme: dict) -> Optional[dict]:
        """解析单个视频对象"""
        try:
            video_id = str(aweme.get("aweme_id", ""))
            title = aweme.get("desc", "") or f"视频_{video_id}"

            author_info = aweme.get("author", {})
            author = author_info.get("nickname", "")

            share_url = aweme.get("share_url", "")
            if not share_url and video_id:
                share_url = f"https://www.douyin.com/video/{video_id}"

            video_data = aweme.get("video", {})
            duration = video_data.get("duration", 0)
            if isinstance(duration, float):
                duration = int(duration)
            # 抖音 API 有时返回毫秒，超过 3600 视为毫秒
            if duration > 3600:
                duration = duration // 1000

            # 提取视频 URL — 优先使用合并流（含音轨）
            # play_addr = 合并视频+音频，bit_rate = 纯视频（无音轨）
            video_url = ""
            play_addr = video_data.get("play_addr", {})
            url_list = play_addr.get("url_list", [])
            if url_list:
                video_url = url_list[0]

            # 备用：bit_rate（可能是分离的纯视频）
            if not video_url:
                bit_rate_list = video_data.get("bit_rate", [])
                if bit_rate_list:
                    best = bit_rate_list[-1]
                    addr = best.get("play_addr", {})
                    url_list = addr.get("url_list", [])
                    if url_list:
                        video_url = url_list[0]

            create_time = aweme.get("create_time", 0)
            statistics = aweme.get("statistics", {})

            return {
                "video_id": video_id,
                "title": title,
                "author": author,
                "share_url": share_url,
                "video_url": video_url,
                "duration": duration,
                "publish_time": create_time,
                "digg_count": statistics.get("digg_count", 0),
                "comment_count": statistics.get("comment_count", 0),
                "share_count": statistics.get("share_count", 0),
                "folder": "默认收藏夹",
                "source": "playwright_browser",
            }
        except Exception as e:
            logger.warning(f"解析视频失败: {e}")
            return None

    def print_summary(self):
        """打印摘要"""
        if not self.videos:
            print("\n⚠️ 未抓取到任何视频")
            return

        print(f"\n{'='*60}")
        print(f"📊 抓取结果摘要")
        print(f"{'='*60}")
        print(f"  总视频数: {len(self.videos)}")

        total_duration = sum(v.get("duration", 0) for v in self.videos)
        hours = total_duration // 3600
        minutes = (total_duration % 3600) // 60
        print(f"  总时长: {hours} 小时 {minutes} 分钟")

        if total_duration > 0:
            est = total_duration / 3600 / 5
            print(f"  预估 Whisper 转写时间: ~{est:.1f} 小时 (GPU medium)")

        print(f"\n  示例:")
        for i, v in enumerate(self.videos[:5], 1):
            title = v["title"][:40]
            author = v.get("author", "?")
            dur = v.get("duration", 0)
            print(f"  {i}. [{author}] {title} ({dur}s)")
        print(f"{'='*60}\n")
