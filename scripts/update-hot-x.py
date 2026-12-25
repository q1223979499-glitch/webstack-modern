#!/usr/bin/env python3
"""GitHub Actions 定时更新 data/hot.json 里的 X 热榜（只中日韩三地，2026-12-25 从 Muse 定时任务迁来，零额度）。

流程：Parallel 分别搜日本、韩国、中文三路 X 热榜 -> 各路解析 -> 按三地轮流拼成前 10 条
-> 写回 data/hot.json（只动 X 与 X中文区两路；抖音收藏/热搜两路写回前先读线上 raw、以线上为准同步，
防本地漂移清空线上抖音，事例 9 长效 guard，2026-12-13 老大定）-> 打印结果。
调用：python3 update-hot-x.py
退出码 0=已更新，1=没抓到足够数据（旧文件不动），2=运行出错。
"""
import json
import re
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOT_JSON = HERE.parent / "data" / "hot.json"
MIN_ITEMS = 5
MAX_ITEMS = 10
PER_REGION = 5
ONLINE_HOT_JSON = "https://raw.githubusercontent.com/q1223979499-glitch/webstack-modern/main/data/hot.json"


def sync_source_from_online(data, name):
    """写回前以线上为准同步指定路（事例 9 长效 guard，2026-12-13 老大定）。

    线上拉不到、或线上该路为空而本地非空时，保留本地版本，只警告不阻断，
    避免网络故障或线上误清空反过来把本地好数据冲掉。
    """
    try:
        op = urllib.request.build_opener()
        with op.open(ONLINE_HOT_JSON, timeout=20) as r:
            online = json.load(r)
    except Exception as e:
        print(f"警告：拉线上 hot.json 失败（{e}），{name}路保留本地版本")
        return
    online_src = next((s for s in online.get("sources", []) if s.get("name") == name), None)
    local_src = next((s for s in data.get("sources", []) if s.get("name") == name), None)
    if online_src is None or local_src is None:
        print(f"警告：线上或本地缺{name}路，保留本地版本")
        return
    if not online_src.get("items") and local_src.get("items"):
        print(f"警告：线上{name}路为空、本地有 {len(local_src['items'])} 条，保留本地不清空")
        return
    if online_src != local_src:
        print(f"{name}路已按线上同步（线上 {len(online_src.get('items', []))} 条，"
              f"更新于 {online_src.get('updated_at')}）")
    local_src.clear()
    local_src.update(online_src)

REGIONS = [
    {
        "name": "日本",
        "objective": "List the current top 10 trending topics on X (Twitter) in Japan, each with its rank, topic name, and post count if shown",
        "search_queries": ["X Twitter trending topics Japan today", "Twitter trending Japan top 10"],
    },
    {
        "name": "韩国",
        "objective": "List the current top 10 trending topics on X (Twitter) in South Korea, each with its rank, topic name, and post count if shown",
        "search_queries": ["X Twitter trending topics South Korea today", "Twitter trending South Korea top 10"],
    },
    {
        "name": "中文",
        "objective": "List the current top trending Chinese-language topics and hashtags on X (Twitter), among Chinese-speaking users, each with its rank, topic name, and post count if shown",
        "search_queries": ["trends24 China X trending topics", "getdaytrends China twitter trends", "X trending topics China today"],
    },
]


PARALLEL_ENDPOINT = "https://mcp.parallel.ai/mcp"


class ParallelClient:
    """Parallel MCP 匿名客户端（免费档 web_search），GitHub Actions 里自跑用。"""

    def __init__(self):
        self.session = None
        self.protocol = "2025-11-25"
        self.sequence = 0

    def _post(self, payload):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            pf = Path(tmp) / "payload.json"
            pf.write_text(json.dumps(payload), encoding="utf-8")
            hf = Path(tmp) / "headers.txt"
            bf = Path(tmp) / "body.txt"
            headers = [
                "Content-Type: application/json",
                "Accept: application/json, text/event-stream",
                f"MCP-Protocol-Version: {self.protocol}",
                "User-Agent: muse-hot-x-actions/1",
            ]
            if self.session:
                headers.append(f"Mcp-Session-Id: {self.session}")
            cmd = ["curl", "-sS", "--max-time", "120", "-X", "POST", PARALLEL_ENDPOINT,
                   "--data-binary", f"@{pf}", "-D", str(hf), "-o", str(bf)]
            for h in headers:
                cmd += ["-H", h]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=150)
            if proc.returncode != 0:
                raise RuntimeError(f"curl 失败：{proc.stderr.strip()[:200]}")
            status = 0
            for line in hf.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.lower().startswith("http/"):
                    try:
                        status = int(line.split()[1])
                    except (IndexError, ValueError):
                        pass
                if line.lower().startswith("mcp-session-id:"):
                    self.session = line.split(":", 1)[1].strip()
            return status, bf.read_bytes()

    def send(self, method, params, notification=False):
        self.sequence += 1
        body = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            body["id"] = self.sequence
        status, raw = self._post(body)
        if notification:
            if status != 202:
                raise RuntimeError(f"初始化通知被拒 HTTP {status}")
            return None
        if not 200 <= status < 300:
            raise RuntimeError(f"Parallel HTTP {status}")
        text = raw.decode("utf-8", errors="replace")
        candidates = [text] if text.lstrip().startswith("{") else [
            ln[5:].lstrip() for ln in text.splitlines() if ln.startswith("data:")
        ]
        for cand in candidates:
            try:
                msg = json.loads(cand)
            except json.JSONDecodeError:
                continue
            if isinstance(msg, dict) and msg.get("id") == self.sequence:
                if "error" in msg:
                    raise RuntimeError(f"Parallel 错误：{msg['error']}")
                return msg.get("result", {})
        raise RuntimeError("Parallel 响应里没有匹配结果")

    def initialize(self):
        result = self.send("initialize", {
            "protocolVersion": self.protocol,
            "capabilities": {},
            "clientInfo": {"name": "muse-hot-x-actions", "version": "1"},
        })
        if isinstance(result.get("protocolVersion"), str):
            self.protocol = result["protocolVersion"]
        self.send("notifications/initialized", {}, notification=True)


_client = None


def fetch_region(region, tag):
    global _client
    if _client is None:
        _client = ParallelClient()
        _client.initialize()
    outer = _client.send("tools/call", {
        "name": "web_search",
        "arguments": {"objective": region["objective"], "search_queries": region["search_queries"]},
    })
    if outer.get("isError"):
        raise RuntimeError(f"Parallel 调用失败（{region['name']}）")
    inner = json.loads(outer["content"][0]["text"])
    return inner.get("results", [])


def parse_endless(text, limit=PER_REGION):
    """通用编号列表格式：1. [标题](x.com/search?q=...), 52.6K posts"""
    items = []
    for m in re.finditer(
        r"^\d+\.\s*\[([^\]]+)\]\((?:https?://)?x\.com/search\?([^)]+)\)(?:,\s*([\d.,]+[KM]?)\s*posts)?",
        text, re.M,
    ):
        title, q, posts = m.group(1), m.group(2), m.group(3)
        items.append({
            "title": title.strip(),
            "url": f"https://x.com/search?{q}",
            "heat": f"{posts} posts" if posts else "",
        })
        if len(items) >= limit:
            break
    return items


def parse_xholic(text, limit=PER_REGION):
    """xholic.ai 格式：1. [\\#标题 (search on X, opens in a new tab)](x.com/search?q=...)"""
    items = []
    for m in re.finditer(
        r"^\d+\.\s*\[([^\]]+)\]\((?:https?://)?x\.com/search\?([^)]+)\)",
        text, re.M,
    ):
        title, q = m.group(1), m.group(2)
        title = re.sub(r"\s*\(search on X.*$", "", title)
        title = title.replace("\\#", "#").strip()
        if not title:
            continue
        items.append({"title": title, "url": f"https://x.com/search?{q}", "heat": ""})
        if len(items) >= limit:
            break
    return items


def parse_table(text, limit=PER_REGION):
    """dataxapi 表格格式：1 | #话题 | NEW（或 ▲ 2 / ▼ 1）"""
    from urllib.parse import quote
    items = []
    for m in re.finditer(r"^\s*\d+\s*\|\s*([^|]+?)\s*\|", text, re.M):
        title = m.group(1).strip()
        if not title or title.lower() in ("topic", "#"):
            continue
        items.append({
            "title": title,
            "url": f"https://x.com/search?q={quote(title)}",
            "heat": "",
        })
        if len(items) >= limit:
            break
    return items


def is_chinese(title):
    """中文话题：含汉字，且不含日文假名（日文汉字+假名会被排除）。"""
    has_hanzi = re.search(r"[\u4e00-\u9fff]", title) is not None
    has_kana = re.search(r"[\u3040-\u30ff]", title) is not None
    return has_hanzi and not has_kana


def parse_region_results(results, limit=PER_REGION):
    """从一路搜索结果里解析榜单：先试通用格式，再试 xholic 格式，最后试表格格式。"""
    items = []
    for res in results:
        blobs = "\n".join(res.get("excerpts", []))
        items = parse_endless(blobs, limit)
        if not items:
            items = parse_xholic(blobs, limit)
        if not items:
            items = parse_table(blobs, limit)
        if items:
            break
    return items


def merge_round_robin(per_region):
    """三地轮流取：日本、韩国、中文各取 1 条循环，拼满 10 条，标题去重。"""
    merged, seen = [], set()
    idx = 0
    while len(merged) < MAX_ITEMS:
        added = False
        for lst in per_region:
            if idx < len(lst):
                it = lst[idx]
                key = it["title"].lower()
                if key not in seen:
                    seen.add(key)
                    merged.append(it)
                    added = True
                    if len(merged) >= MAX_ITEMS:
                        break
        if not added:
            break
        idx += 1
    return merged


def fetch_trendingsoup(code, limit=PER_REGION):
    """直抓 trendingsoup 某国 X 趋势页（jp/kr），锚文本即话题名。失败返回空，调用方回退 Parallel。"""
    import html as _html
    req = urllib.request.Request(f"https://www.trendingsoup.com/xtrends/{code}",
                                 headers={"User-Agent": "Mozilla/5.0 muse-hot-x-actions/1"})
    with urllib.request.urlopen(req, timeout=30) as r:
        page = r.read().decode("utf-8", errors="replace")
    items, seen = [], set()
    for m in re.finditer(r'<a[^>]+href="(https://x\.com/search\?[^"]+)"[^>]*>(.*?)</a>', page, re.S):
        title = _html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(2)))).strip()
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())
        items.append({"title": title, "heat": "", "url": _html.unescape(m.group(1))})
        if len(items) >= limit:
            break
    return items


def fetch_cn_topics(limit=MAX_ITEMS):
    """X中文区热搜：直抓 xbluev 中文 X 话题榜（按热度排名，含浏览量）。
    标题是关键词簇（如「算力：AI、小时、一半」），链接跳 X 搜主词。失败返回空，调用方回退 Parallel 中文路。"""
    from urllib.parse import quote
    req = urllib.request.Request("https://xbluev.com/en/trends",
                                 headers={"User-Agent": "Mozilla/5.0 muse-hot-x-actions/1"})
    with urllib.request.urlopen(req, timeout=30) as r:
        page = r.read().decode("utf-8", errors="replace")
    import html as _html
    items, seen = [], set()
    for m in re.finditer(r'href="/en/trends/\d+"[^>]*>(.*?)</a>', page, re.S):
        t = _html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(1)))).strip()
        mm = re.match(r"^(\d+)\s+(.+?)\s+([\d.]+[KM]?) views", t)
        if not mm:
            continue
        title = mm.group(2).strip()
        if title in seen:
            continue
        seen.add(title)
        main_kw = re.split(r"[：:]", title)[0].strip()
        items.append({"title": title, "heat": f"{mm.group(3)} views",
                      "url": f"https://x.com/search?q={quote(main_kw)}&src=trend_click&vertical=trends"})
        if len(items) >= limit:
            break
    return items


def main():
    # 左块 X 热榜：日/韩直抓 trendingsoup（稳），中文取 xbluev 中文话题主词，三地轮流拼 10 条；
    # 直抓不足 3 条时回退 Parallel 搜索路。右块 X中文区用 xbluev 全簇标题（见下）。
    per_region = []
    for code, region in zip(["jp", "kr"], REGIONS[:2]):
        try:
            items = fetch_trendingsoup(code)
        except Exception as e:
            print(f"{region['name']}路直抓失败：{e}")
            items = []
        if len(items) < 3:
            try:
                items = parse_region_results(fetch_region(region, code))
            except Exception as e:
                print(f"{region['name']}路 Parallel 回退失败：{e}")
        print(f"{region['name']}路抓到 {len(items)} 条")
        per_region.append(items)
    try:
        cn_full = fetch_cn_topics()
    except Exception as e:
        print(f"X中文区直抓失败：{e}")
        cn_full = []
    cn_short = []
    for it in cn_full[:PER_REGION]:
        main_kw = re.split(r"[：:]", it["title"])[0].strip()
        cn_short.append({"title": main_kw, "heat": it.get("heat", ""), "url": it["url"]})
    if len(cn_short) < 3:
        try:
            alt = parse_region_results(fetch_region(REGIONS[2], "cn"), MAX_ITEMS)
            cn_short = [it for it in alt if is_chinese(it["title"])][:PER_REGION]
        except Exception as e:
            print(f"中文路 Parallel 回退失败：{e}")
    print(f"中文路抓到 {len(cn_short)} 条")
    per_region.append(cn_short)

    items = merge_round_robin(per_region)
    if len(items) < MIN_ITEMS:
        print(f"三地一共只抓到 {len(items)} 条，不足 {MIN_ITEMS} 条，旧文件不动")
        return 1

    now = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")
    data = json.loads(HOT_JSON.read_text(encoding="utf-8"))
    for _n in ("抖音收藏", "抖音热搜", "抖音"):
        sync_source_from_online(data, _n)
    for src in data.get("sources", []):
        if src.get("name") == "X":
            src["items"] = [
                {"rank": i + 1, "title": it["title"], "heat": it.get("heat", ""), "url": it["url"]}
                for i, it in enumerate(items[:MAX_ITEMS])
            ]
            src["updated_at"] = now
    cn_items = cn_full
    print(f"X中文区（xbluev）抓到 {len(cn_items)} 条")
    if len(cn_items) >= 3:
        cn_src = next((s for s in data.get("sources", []) if s.get("name") == "X中文区"), None)
        if cn_src is None:
            cn_src = {"name": "X中文区", "items": [], "updated_at": now}
            data.setdefault("sources", []).append(cn_src)
        cn_src["items"] = [
            {"rank": i + 1, "title": it["title"], "heat": it.get("heat", ""), "url": it["url"]}
            for i, it in enumerate(cn_items)
        ]
        cn_src["updated_at"] = now
        print(f"X中文区段已更新 {len(cn_items)} 条")
    else:
        print(f"中文路只有 {len(cn_items)} 条，X中文区段保留旧数据不动")
    data["updated_at"] = now
    HOT_JSON.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已更新 {len(items)} 条 X 热榜（中日韩），更新于 {now}")
    for it in items[:MAX_ITEMS]:
        print(f"  {it['title']} {it.get('heat','')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
