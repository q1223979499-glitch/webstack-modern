#!/usr/bin/env python3
"""定时更新个人站 data/radar.json（资源雷达栏目，热点下面）。

数据来自老大自己的资源雷达 https://radar.06516826.xyz:8443 （免登录可读）：
- 今日精选：/api/digests 最新一期 daily 精选，逐条取详情
- 最新收录：/api/items?sort=newest 最新 10 条
写成与 hot.json 相同的 sources 结构，模板复用热榜样式渲染。
调用：python3 update-radar.py
退出码 0=已更新，1=没抓到可用数据（旧文件不动），2=运行出错。
一路抓不到时保留该路旧数据，只更新抓到的那路；两路都空才不动文件。
"""
import json
import ssl
import sys
import time
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
import os
RADAR_JSON = Path(os.environ.get("RADAR_JSON") or (HERE.parent / "data" / "radar.json"))
BASE = "https://radar.06516826.xyz:8443"
MAX_ITEMS = 10

# 分类标签兜底（2026-12-13 从 /api/taxonomy 实测；雷达连接不稳时拉不到分类表就用这份）
FALLBACK_LABELS = {
    "ai": "AI 额度", "cloud": "云服务", "vps": "VPS/主机", "domain": "域名/建站",
    "opensource": "开源软件", "software": "软件授权", "dev": "开发/工程",
    "design": "设计/素材", "security": "安全/网络", "hardware": "硬件/数码",
    "media": "影音会员", "game": "游戏", "carpool": "拼车/合租", "trade": "二手/交易",
    "finance": "经济/商业", "stock": "股票/市场", "tech": "科技动态", "news": "综合资讯",
    "goods": "实物/优惠", "lottery": "抽奖/抽选", "offline": "实物福利",
    "invite": "邀请码", "edu": "教育/考试", "pan": "网盘资源", "course": "网课/教程",
    "other": "其它",
}


def fetch_json(path, tries=3):
    """雷达接口连接不稳（响应中途被截断），每个请求重试几次再放弃。"""
    url = BASE + path
    last_err = None
    for attempt in range(tries):
        if attempt:
            time.sleep(2 * attempt)
        req = urllib.request.Request(url, headers={"User-Agent": "wl-nav-radar-sync/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.load(r)
        except ssl.SSLError:
            try:
                ctx = ssl._create_unverified_context()
                with urllib.request.urlopen(req, timeout=25, context=ctx) as r:
                    return json.load(r)
            except Exception as e:
                last_err = e
        except Exception as e:
            last_err = e
    raise last_err


def category_labels():
    try:
        tax = fetch_json("/api/taxonomy")
        labels = {c["key"]: c["label"] for c in tax.get("categories", [])}
        return labels or dict(FALLBACK_LABELS)
    except Exception as e:
        print(f"警告：拉分类表失败（{e}），用内置分类标签兜底")
        return dict(FALLBACK_LABELS)


def fmt_time(iso):
    """published_at（UTC ISO）转北京时间 MM-DD HH:MM。"""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00")) + timedelta(hours=8)
        return dt.strftime("%m-%d %H:%M")
    except Exception:
        return ""


def to_item(it, labels, with_time):
    cat = labels.get(it.get("category"), it.get("category") or "")
    heat = cat
    if with_time:
        t = fmt_time(it.get("published_at") or it.get("first_seen_at") or "")
        heat = f"{cat} · {t}" if cat and t else (cat or t)
    return {"title": (it.get("title") or "").strip(), "heat": heat, "url": it.get("url") or ""}


def fetch_digest_items(labels):
    digests = fetch_json("/api/digests").get("digests", [])
    daily = [d for d in digests if d.get("kind") == "daily"] or digests
    if not daily:
        return []
    ids = json.loads(daily[0].get("item_ids") or "[]")[:MAX_ITEMS]
    items = []
    for iid in ids:
        try:
            it = fetch_json(f"/api/items/{iid}")
        except Exception as e:
            print(f"警告：精选条目 {iid} 拉取失败（{e}），跳过")
            continue
        item = to_item(it, labels, with_time=False)
        if item["title"] and item["url"]:
            items.append(item)
    return items


def fetch_latest_items(labels):
    data = fetch_json(f"/api/items?limit={MAX_ITEMS}&sort=newest")
    items = []
    for it in data.get("items", []):
        item = to_item(it, labels, with_time=True)
        if item["title"] and item["url"]:
            items.append(item)
    return items[:MAX_ITEMS]


def main():
    labels = category_labels()
    fetched = {}
    errors = []
    for name, fn in [("今日精选", fetch_digest_items), ("最新收录", fetch_latest_items)]:
        try:
            items = fn(labels)
        except Exception as e:
            print(f"{name}路失败：{e}")
            errors.append(name)
            items = []
        print(f"{name}路抓到 {len(items)} 条")
        fetched[name] = items

    if not any(fetched.values()):
        if len(errors) == 2:
            print("两路都出错，旧文件不动")
            return 2
        print("两路都没抓到数据，旧文件不动")
        return 1

    now = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")
    old = {}
    if RADAR_JSON.exists():
        try:
            old = {s.get("name"): s for s in json.loads(
                RADAR_JSON.read_text(encoding="utf-8")).get("sources", [])}
        except Exception:
            old = {}

    sources = []
    for name in ["今日精选", "最新收录"]:
        items = fetched[name]
        if items:
            sources.append({
                "name": name,
                "updated_at": now,
                "items": [{"rank": i + 1, **it} for i, it in enumerate(items)],
            })
        elif name in old and old[name].get("items"):
            print(f"{name}路没抓到新数据，保留旧的 {len(old[name]['items'])} 条")
            sources.append(old[name])

    data = {"updated_at": now, "sources": sources}
    RADAR_JSON.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已更新资源雷达（{'、'.join(s['name'] + ' ' + str(len(s['items'])) + ' 条' for s in sources)}），更新于 {now}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
