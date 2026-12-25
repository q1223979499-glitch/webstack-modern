#!/usr/bin/env python3
"""GitHub Actions 定时更新 data/hot.json 里的抖音热搜段。

只替换“抖音热搜”；写回前先从线上同步“抖音收藏”和“X”，避免本地旧文件冲掉对方数据。
抓取失败或条目不足时保留旧热搜段，不编造标题、热度或链接。

调用：python3 update-hot-douyin.py
退出码 0=已更新，1=没抓到足够数据（旧文件不动），2=运行出错。
"""
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOT_JSON = HERE.parent / "data" / "hot.json"
ONLINE_HOT_JSON = "https://raw.githubusercontent.com/q1223979499-glitch/webstack-modern/main/data/hot.json"
MAX_ITEMS = 10
MIN_ITEMS = 5
API = "https://www.douyin.com/aweme/v1/web/hot/search/list/"
PARAMS = {
    "device_platform": "webapp",
    "aid": "6383",
    "channel": "channel_pc_web",
    "detail_list": "1",
    "source": "6",
    "pc_client_type": "1",
    "version_code": "170400",
    "version_name": "17.4.0",
    "cookie_enabled": "true",
    "screen_width": "1920",
    "screen_height": "1080",
    "browser_language": "zh-CN",
    "browser_platform": "Win32",
    "browser_name": "Chrome",
    "browser_version": "131.0.0.0",
    "browser_online": "true",
    "engine_name": "Blink",
    "engine_version": "131.0.0.0",
    "os_name": "Windows",
    "os_version": "10",
    "platform": "PC",
}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Referer": "https://www.douyin.com/",
    "Accept": "application/json, text/plain, */*",
}


def sync_source_from_online(data, name):
    """写回前以线上为准同步指定段；线上拉不到时保留本地版本，只警告不阻断。"""
    try:
        req = urllib.request.Request(ONLINE_HOT_JSON, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=20) as r:
            online = json.load(r)
    except Exception as e:
        print(f"警告：拉线上 hot.json 失败（{e}），{name}段保留本地版本")
        return

    online_src = next((s for s in online.get("sources", []) if s.get("name") == name), None)
    local_src = next((s for s in data.get("sources", []) if s.get("name") == name), None)
    if online_src is None or local_src is None:
        print(f"警告：线上或本地缺{name}段，保留本地版本")
        return
    if not online_src.get("items") and local_src.get("items"):
        print(f"警告：线上{name}段为空、本地有 {len(local_src['items'])} 条，保留本地不清空")
        return
    if online_src != local_src:
        print(f"{name}段已按线上同步（线上 {len(online_src.get('items', []))} 条，"
              f"更新于 {online_src.get('updated_at')}）")
    local_src.clear()
    local_src.update(online_src)


def fetch_hot_words():
    url = API + "?" + urllib.parse.urlencode(PARAMS)
    last_err = None
    for attempt in range(3):
        if attempt:
            time.sleep(2 * attempt)
        req = urllib.request.Request(url, headers=HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                payload = json.load(r)
            if payload.get("status_code") not in (0, None):
                raise RuntimeError(f"接口返回 status_code={payload.get('status_code')}")
            words = (payload.get("data") or {}).get("word_list") or []
            if words:
                return words
            raise RuntimeError("接口返回空 word_list")
        except Exception as e:
            last_err = e
    raise last_err


def format_heat(value):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return ""
    if value >= 10000:
        return f"{value / 10000:.1f}万热度".replace(".0万热度", "万热度")
    return f"{value}热度"


def to_items(words):
    items = []
    seen = set()
    for word in words:
        title = (word.get("word") or "").strip()
        hot_value = word.get("hot_value")
        if not title or title in seen or not hot_value:
            continue
        seen.add(title)
        group_id = str(word.get("group_id") or "").strip()
        if group_id:
            url = f"https://www.douyin.com/hot/{group_id}"
        else:
            url = "https://www.douyin.com/search/" + urllib.parse.quote(title)
        items.append({
            "title": title,
            "heat": format_heat(word.get("hot_value")),
            "url": url,
        })
        if len(items) >= MAX_ITEMS:
            break
    return items


def main():
    try:
        words = fetch_hot_words()
        items = to_items(words)
    except Exception as e:
        print(f"抖音热搜抓取失败：{e}")
        return 2

    if len(items) < MIN_ITEMS:
        print(f"只抓到 {len(items)} 条，不足 {MIN_ITEMS} 条，旧热搜段不动")
        return 1

    now = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")
    data = json.loads(HOT_JSON.read_text(encoding="utf-8"))
    sync_source_from_online(data, "抖音收藏")
    sync_source_from_online(data, "X")

    hot_src = next((s for s in data.get("sources", []) if s.get("name") == "抖音热搜"), None)
    if hot_src is None:
        hot_src = {"name": "抖音热搜", "updated_at": "", "items": []}
        data.setdefault("sources", []).append(hot_src)

    hot_src["items"] = [
        {"rank": i + 1, "title": it["title"], "heat": it["heat"], "url": it["url"]}
        for i, it in enumerate(items)
    ]
    hot_src["updated_at"] = now
    data["updated_at"] = now

    HOT_JSON.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已更新 {len(items)} 条抖音热搜，更新于 {now}")
    for it in items:
        print(f"  {it['title']} {it['heat']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
