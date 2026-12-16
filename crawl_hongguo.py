# -*- coding: utf-8 -*-
"""
红果短剧「更新季数」排行榜爬虫
==============================
数据来源：红果短剧官网 https://hongguoduanju.com （SSR 页面，纯标准库抓取，无第三方依赖）

思路：
1. 从官网 /seo-static.xml 拿到全部分类页 / 榜单页地址，逐页翻到底，收集「series_id + 剧名 + 集数」目录池；
2. 用「第X季」正则（支持中文数字/阿拉伯数字、全角括号等）识别多季短剧，
   按去掉季数与标点后的「系列名」归并成候选系列；没有季数后缀的同名条目视为第一季；
3. 对多季系列抓最新一季的详情页，用「相关作品」补全目录里漏掉的季，并拿到最新一季上线时间；
4. 「更新季数」= 官方标题里的最高季号（如「第五十季」记 50 季），官网目录会缺档，
   另给「已收录季数」= 实际抓到详情/条目的季数，供对照；
5. 按更新季数从大到小输出排行榜，同时导出 CSV / JSON。

用法：
    python crawl_hongguo.py                 # 抓取并生成排行榜（自动使用 cache/ 缓存）
    python crawl_hongguo.py --fresh         # 忽略缓存重新抓
    python crawl_hongguo.py --workers 6     # 并发数（默认 6；官网有随机验证码风控，脚本会自动重试）
    python crawl_hongguo.py --top 30        # 显示前 30 名
    python crawl_hongguo.py --max-pages 10  # 每个列表最多翻 10 页（默认 40，调试用）

输出：
    短剧季数.csv    —— 可直接喂给 drama_season_rank.py（列：剧名/更新季数/平台/总集数/最近更新…）
    短剧季数.json   —— 完整明细（每季的 series_id、集数、上线时间等）
"""

import argparse
import concurrent.futures as futures
import csv
import gzip
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

BASE_URL = "https://hongguoduanju.com"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Accept-Encoding": "gzip, deflate",
}

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(HERE, "cache")
CATALOG_FILE = os.path.join(CACHE_DIR, "catalog.json")
DETAIL_FILE = os.path.join(CACHE_DIR, "details.json")

# 「第X季」「第X期」以及省略「第」的「X季」（如「烬九州：三十七季」「…11季」）
SEASON_RE = re.compile(r"(?:第\s*)?([0-9]+|[零〇一二两三四五六七八九十百]+)\s*[季期]")
# 季数标记后面允许出现的后缀（其余情况视为标题正文里的「季」字，不算季数）
TRAIL_OK_RE = re.compile(r"^(?:完结篇|完结|全集|完整版|大结局|篇|版)?$")
# 剧名里混入的控制字符/零宽字符（官网反爬随机插入的 \x00 等），解析前先清掉
CTRL_RE = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u2060\ufeff]")
CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
             "六": 6, "七": 7, "八": 8, "九": 9}
CN_UNITS = {"十": 10, "百": 100}
CARD_RE = re.compile(r'<a[^>]*href="/detail\?series_id=(\d+)"[^>]*>(.*?)</a>', re.S)

_lock = threading.Lock()


# ---------------------------------------------------------------------------
# 文本解析工具
# ---------------------------------------------------------------------------
def cn2int(s: str):
    """中文数字转整数：十二 -> 12，二十 -> 20，一百零五 -> 105；阿拉伯数字直接转。"""
    if s.isdigit():
        return int(s)
    total, num = 0, 0
    for ch in s:
        if ch in CN_DIGITS:
            num = CN_DIGITS[ch]
        elif ch in CN_UNITS:
            total += (num if num else 1) * CN_UNITS[ch]
            num = 0
        else:
            return None
    return total + num


def clean_title(title: str) -> str:
    """清理剧名：去掉控制字符/零宽字符，还原康熙部首等形近字，去掉结尾的「封面」，合并多余空白。"""
    t = CTRL_RE.sub("", title)
    # 官网会把个别字换成康熙部首（如「第⼀季」的 ⼀=U+2F00），统一还原成常用汉字，避免漏识别
    t = "".join(
        unicodedata.normalize("NFKC", ch) if "\u2e80" <= ch <= "\u2fdf" or "\uf900" <= ch <= "\ufaff" else ch
        for ch in t
    )
    t = re.sub(r"\s+", " ", t).strip()
    while t.endswith("封面"):
        t = t[:-2].strip()
    return t


def series_key(base: str) -> str:
    """系列归并键：去掉所有标点、空白、括号，只保留文字数字，避免全半角/标点差异导致同系列被拆开。"""
    return re.sub(r"[\W_]+", "", base)


def parse_season(title: str):
    """解析季数标记（第X季 / 第X期 / 省略「第」的 X季）→ (归并键, 季序号, 展示名)。
    无季数标记返回 None。"""
    title = clean_title(title)
    for m in reversed(list(SEASON_RE.finditer(title))):
        no = cn2int(m.group(1))
        if not no or no <= 0:
            continue
        raw_base = title[: m.start()]
        display = re.sub(r"[\s\-_:：·•,，、。.!！?？~～（(【\[]+$", "", raw_base.strip())
        has_di = title[m.start(): m.end()].startswith("第")
        if not has_di:
            # 省略「第」的写法有误判风险：要求标记在标题末尾，且排除「三餐四季」这类成语
            if not TRAIL_OK_RE.match(title[m.end():]):
                continue
            if not display or display.endswith("餐"):
                continue
        key = series_key(raw_base)
        if not key:
            continue
        return key, no, display or key
    return None


def ts_to_date(ts) -> str:
    try:
        return datetime.fromtimestamp(int(ts), timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# 抓取
# ---------------------------------------------------------------------------
def fetch(url: str, retries: int = 6, timeout: int = 25):
    """抓取页面，返回 (status, text)。status=0 表示重试后仍失败；404 直接返回。
    官网有随机触发的字节风控页（jsvmprt / 验证码中间页），这里自动等待重试。"""
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    data = gzip.decompress(data)
                text = data.decode("utf-8", "ignore")
                status = resp.status
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return 404, ""
            time.sleep(0.8 + attempt * 0.8)
            continue
        except Exception:
            time.sleep(0.8 + attempt * 0.8)
            continue

        if "jsvmprt" in text or "验证码中间页" in text:
            time.sleep(1.0 + attempt * 1.2)
            continue
        return status, text
    return 0, ""


# ---------------------------------------------------------------------------
# 页面解析
# ---------------------------------------------------------------------------
def parse_listing(html: str):
    """从列表页解析 [(series_id, 剧名, 集数)]。"""
    out = []
    for sid, body in CARD_RE.findall(html):
        m = re.search(r'alt="([^"]+)"', body)
        if not m:
            continue
        ep = re.search(r"[全共](\d+)集", body)
        out.append((sid, clean_title(m.group(1)), int(ep.group(1)) if ep else None))
    return out


def parse_detail(html: str, sid: str):
    """从详情页解析：剧名、集数、首播时间、所属系列组、相关作品（同系列其他季）。"""
    tm = re.search(r"<title[^>]*>(.*?)</title>", html, re.S)
    name = tm.group(1).split("_高清")[0].strip() if tm else None
    sm = re.search(r'"series_name":"([^"]+)"', html)
    if sm:
        name = sm.group(1)
    if name:
        name = clean_title(name)
    if not name:
        return None
    em = re.search(r'"episode_cnt":(\d+)', html)
    gm = re.search(r'"series_group_id":"(\d+)"', html)
    fm = re.search(r'"first_visible_time":"(\d+)"', html)

    related = []
    i = html.find("related-seasons-title")
    if i > 0:
        seg = html[i:]
        j = seg.find("</section>")
        if j > 0:
            seg = seg[:j]
        for rid, body in re.findall(r'<a[^>]*href="/detail\?series_id=(\d+)"[^>]*>(.*?)</a>', seg, re.S):
            nm = re.search(r'alt="([^"]+)"', body)
            ep = re.search(r"共(\d+)集", body)
            if nm:
                related.append({"id": rid, "name": clean_title(nm.group(1)),
                                "episodes": int(ep.group(1)) if ep else None})
    return {
        "id": sid,
        "name": name,
        "episodes": int(em.group(1)) if em else None,
        "group": gm.group(1) if gm else None,
        "first_time": fm.group(1) if fm else None,
        "related": related,
    }


# ---------------------------------------------------------------------------
# 缓存
# ---------------------------------------------------------------------------
def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# 阶段 1：目录池
# ---------------------------------------------------------------------------
def get_base_urls():
    """从 /seo-static.xml 拿到全部分类/榜单页的基地址（去掉 ?page=N）。"""
    _, xml = fetch(BASE_URL + "/seo-static.xml")
    bases = []
    for u in re.findall(r"<loc>(.*?)</loc>", xml or ""):
        u = u.split("?")[0]
        if ("/category/" in u or "/rank/" in u) and u not in bases:
            bases.append(u)
    return bases


def harvest_catalog(fresh: bool, workers: int, max_pages: int) -> dict:
    """翻遍所有分类/榜单页，返回 {series_id: {"name":..., "episodes":...}}"""
    cached = {} if fresh else load_json(CATALOG_FILE, {})
    if cached:
        # 旧缓存里可能残留反爬注入的 \x00 等控制字符，加载时统一清一遍
        for info in cached.values():
            info["name"] = clean_title(info["name"])
        print(f"[目录] 命中缓存：{len(cached)} 部剧集（--fresh 可重抓）")
        return cached

    bases = get_base_urls()
    print(f"[目录] 共 {len(bases)} 个列表入口（分类/子分类/榜单），逐页翻到底…")

    def work(base: str):
        out, prev_ids = {}, None
        for page in range(1, max_pages + 1):
            url = base if page == 1 else f"{base}?page={page}"
            status, html = fetch(url)
            if status != 200 or not html:
                break
            items = parse_listing(html)
            if not items:
                break
            ids = tuple(s for s, _, _ in items)
            if ids == prev_ids:      # 翻到底后重复返回最后一页
                break
            prev_ids = ids
            for sid, name, ep in items:
                if sid not in out:
                    out[sid] = {"name": name, "episodes": ep}
        return base, out

    catalog = {}
    with futures.ThreadPoolExecutor(max_workers=workers) as ex:
        for i, (base, out) in enumerate(ex.map(work, bases), 1):
            for sid, info in out.items():
                old = catalog.get(sid)
                if old is None or (not old.get("episodes") and info.get("episodes")):
                    catalog[sid] = info
            if i % 10 == 0 or i == len(bases):
                print(f"[目录] {i}/{len(bases)} 个入口，已收集 {len(catalog)} 部剧集")

    save_json(CATALOG_FILE, catalog)
    return catalog


# ---------------------------------------------------------------------------
# 阶段 2：归并候选系列
# ---------------------------------------------------------------------------
def build_candidates(catalog: dict) -> dict:
    """{归并键: {"name": 展示名, "seasons": {季序号: {"id","name","episodes"}}}}"""
    groups, plain = {}, {}
    for sid, info in catalog.items():
        name = info["name"]
        p = parse_season(name)
        if p:
            key, no, display = p
            g = groups.setdefault(key, {"name": display, "seasons": {}})
            g["seasons"].setdefault(no, {"id": sid, "name": name, "episodes": info.get("episodes")})
        else:
            plain.setdefault(series_key(name), []).append((sid, name, info.get("episodes")))
    # 没有「第X季」后缀的同名条目 → 第一季
    for key, g in groups.items():
        for sid, name, ep in plain.get(key, []):
            g["seasons"].setdefault(1, {"id": sid, "name": name, "episodes": ep})
    # 展示名：优先最低季去掉季数后的名字
    for key, g in groups.items():
        low = min(g["seasons"])
        p = parse_season(g["seasons"][low]["name"])
        g["name"] = (p[2] if p else g["seasons"][low]["name"]) or key
    return groups


# ---------------------------------------------------------------------------
# 阶段 3：详情页补齐（相关作品 + 上线时间）
# ---------------------------------------------------------------------------
def get_detail(sid: str, cache: dict, fresh: bool) -> dict:
    if not fresh and cache.get(sid) is not None:
        return cache[sid]
    _, html = fetch(f"{BASE_URL}/detail?series_id={sid}")
    info = parse_detail(html, sid) if html else None
    with _lock:
        cache[sid] = info
    return info


def crawl_details(sids: list, cache: dict, fresh: bool, workers: int):
    todo = [s for s in sids if fresh or cache.get(s) is None]
    if not todo:
        return
    done = 0

    def work(sid):
        _, html = fetch(f"{BASE_URL}/detail?series_id={sid}")
        return sid, (parse_detail(html, sid) if html else None)

    with futures.ThreadPoolExecutor(max_workers=workers) as ex:
        for sid, info in ex.map(work, todo):
            with _lock:
                cache[sid] = info
            done += 1
            if done % 50 == 0 or done == len(todo):
                print(f"[详情] {done}/{len(todo)}")


def enrich_group(key: str, g: dict, cache: dict, fresh: bool, workers: int, all_seasons: bool = False):
    """抓详情页：回填集数/上线时间，并把「相关作品」里同系列的季补进 seasons。"""
    seasons = g["seasons"]
    target_ids = [seasons[no]["id"] for no in sorted(seasons, reverse=True)]
    if not all_seasons:
        target_ids = target_ids[:1]          # 默认只抓最新一季
    crawl_details(target_ids, cache, fresh, workers)
    for sid in target_ids:
        info = cache.get(sid)
        if not info:
            continue
        for no, s in seasons.items():
            if s["id"] == sid:
                if info.get("episodes"):
                    s["episodes"] = info["episodes"]
                if info.get("first_time"):
                    s["first_time"] = info["first_time"]
        for r in info.get("related", []):
            p = parse_season(r["name"])
            if not p:
                continue
            rkey, rno, _ = p
            if rkey != key:
                continue                     # 同组衍生剧（名字不同）不算季
            if rno not in seasons:
                seasons[rno] = {"id": r["id"], "name": r["name"],
                                "episodes": r.get("episodes"), "first_time": None}
            elif not seasons[rno].get("episodes") and r.get("episodes"):
                seasons[rno]["episodes"] = r.get("episodes")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="红果短剧更新季数排行榜爬虫")
    ap.add_argument("--fresh", action="store_true", help="忽略缓存重新抓取")
    ap.add_argument("--workers", type=int, default=6, help="并发线程数（默认 6）")
    ap.add_argument("--top", type=int, default=20, help="显示前 N 名（默认 20）")
    ap.add_argument("--max-pages", type=int, default=40, help="每个列表入口最多翻多少页（默认 40）")
    ap.add_argument("--max-groups", type=int, default=0, help="只处理前 N 个候选系列（0=全部，调试用）")
    ap.add_argument("--deep-top", type=int, default=30, help="前 N 名抓全部季详情以补齐上线时间（默认 30）")
    ap.add_argument("--out-csv", default=os.path.join(HERE, "短剧季数.csv"))
    ap.add_argument("--out-json", default=os.path.join(HERE, "短剧季数.json"))
    args = ap.parse_args()

    os.makedirs(CACHE_DIR, exist_ok=True)

    # 1. 目录
    catalog = harvest_catalog(args.fresh, args.workers, args.max_pages)
    if not catalog:
        print("目录抓取失败（可能被风控），请稍后重试。")
        return

    # 2. 候选系列
    cand = build_candidates(catalog)
    multi = [(k, g) for k, g in cand.items() if len(g["seasons"]) >= 2]
    # 与最终榜单同序：先按最高季号（=更新季数），再按已收录季数
    multi.sort(key=lambda kv: (max(kv[1]["seasons"]), len(kv[1]["seasons"])), reverse=True)
    if args.max_groups > 0:
        multi = multi[: args.max_groups]
    print(f"[候选] 目录 {len(catalog)} 部，含「第X季」的系列 {len(cand)} 个，其中多季系列 {len(multi)} 个")

    # 3. 详情缓存 + 补齐
    cache = {} if args.fresh else load_json(DETAIL_FILE, {})
    cache = {k: v for k, v in cache.items() if v}

    # 先并发抓「最新一季」详情
    first_batch = []
    for k, g in multi:
        top_no = max(g["seasons"])
        first_batch.append(g["seasons"][top_no]["id"])
    crawl_details(first_batch, cache, args.fresh, args.workers)

    series_result = []
    for idx, (key, g) in enumerate(multi, 1):
        enrich_group(key, g, cache, args.fresh, args.workers,
                     all_seasons=(idx <= args.deep_top))
        seasons = g["seasons"]
        eps = list(seasons.values())
        total_ep = sum(s.get("episodes") or 0 for s in eps)
        latest_no = max(seasons)
        latest = seasons[latest_no]
        dates = [s.get("first_time") for s in eps if s.get("first_time")]
        collected = len(seasons)
        # 更新季数：以官方标题里的最高季号为准（官网目录会缺档，但「第N季」说明该季确实存在）
        season_count = max(latest_no, collected)
        series_result.append({
            "剧名": g["name"],
            "更新季数": season_count,
            "已收录季数": collected,
            "最高季": latest_no,
            "最新一季": latest["name"],
            "最新一季ID": latest["id"],
            "总集数": total_ep,
            "首季上线": ts_to_date(min(dates)) if dates else "",
            "最近更新": ts_to_date(latest.get("first_time")) if latest.get("first_time") else "",
            "平台": "红果短剧",
            "链接": f"{BASE_URL}/detail?series_id={latest['id']}",
            "各季": [
                {"季": no, "剧名": seasons[no]["name"], "series_id": seasons[no]["id"],
                 "集数": seasons[no].get("episodes"),
                 "上线时间": ts_to_date(seasons[no].get("first_time")) if seasons[no].get("first_time") else ""}
                for no in sorted(seasons)
            ],
        })
        if idx % 50 == 0 or idx == len(multi):
            save_json(DETAIL_FILE, cache)
            print(f"[进度] {idx}/{len(multi)} 个系列已处理")

    save_json(DETAIL_FILE, cache)

    # 4. 排序：更新季数从大到小；并列按已收录季数、总集数、剧名
    series_result.sort(key=lambda r: (-r["更新季数"], -r["已收录季数"], -r["总集数"], r["剧名"]))

    # 5. 导出
    csv_fields = ["剧名", "更新季数", "已收录季数", "最高季", "最新一季", "总集数", "平台", "最近更新", "首季上线", "链接"]
    with open(args.out_csv, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=csv_fields, extrasaction="ignore")
        w.writeheader()
        for r in series_result:
            w.writerow(r)
    save_json(args.out_json, series_result)

    # 6. 打印榜单（复用 drama_season_rank 的表格）
    print(f"\n红果短剧更新季数排行榜（共 {len(series_result)} 个系列，按季数从大到小）\n")
    try:
        from drama_season_rank import build_table, rank_items
        rows = [{"剧名": r["剧名"], "更新季数": r["更新季数"], "已收录季数": r["已收录季数"],
                 "最新一季": r["最新一季"], "总集数": r["总集数"], "最近更新": r["最近更新"]}
                for r in series_result]
        ranked = rank_items(rows)
        print(build_table(ranked[: args.top], show_bar=True))
    except Exception as e:
        print("（表格渲染跳过：%s）" % e)
        for i, r in enumerate(series_result[: args.top], 1):
            print(f"{i:>3}. {r['剧名']}  {r['更新季数']}季  最新：{r['最新一季']}  共{r['总集数']}集")

    print(f"\n已导出：{args.out_csv}")
    print(f"已导出：{args.out_json}")


if __name__ == "__main__":
    main()
