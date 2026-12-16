# -*- coding: utf-8 -*-
"""
短剧更新季数排行榜
------------------
按「更新季数」从大到小排序，输出对齐美观的排行榜表格，并可选导出 CSV。

用法示例：
    python drama_season_rank.py                      # 使用内置示例数据
    python drama_season_rank.py -i data.csv          # 从 CSV 导入（需含 剧名/更新季数 列）
    python drama_season_rank.py -i data.json -o out.csv -n 10
    python drama_season_rank.py --min-seasons 3 --no-bar
"""

import argparse
import csv
import json
import os
import unicodedata

# ---------------------------------------------------------------------------
# 内置示例数据（剧名, 平台, 更新季数, 总集数, 最近更新时间）
# 仅作演示，数据非真实统计，可直接替换为你的数据文件
# ---------------------------------------------------------------------------
SAMPLE_DATA = [
    {"剧名": "赘婿逆袭记",       "平台": "抖音",   "更新季数": 6, "总集数": 180, "最近更新": "2026-12-08"},
    {"剧名": "闪婚老公是首富",   "平台": "快手",   "更新季数": 5, "总集数": 150, "最近更新": "2026-12-10"},
    {"剧名": "重生之我在古代当团宠", "平台": "红果", "更新季数": 5, "总集数": 165, "最近更新": "2026-11-30"},
    {"剧名": "总裁的隐婚甜妻",   "平台": "抖音",   "更新季数": 4, "总集数": 120, "最近更新": "2026-12-12"},
    {"剧名": "穿书后我成了反派", "平台": "腾讯视频", "更新季数": 4, "总集数": 132, "最近更新": "2026-12-01"},
    {"剧名": "离婚后她惊艳全球", "平台": "快手",   "更新季数": 4, "总集数": 110, "最近更新": "2026-12-05"},
    {"剧名": "龙王归来",         "平台": "抖音",   "更新季数": 3, "总集数": 96,  "最近更新": "2026-10-20"},
    {"剧名": "神医下山",         "平台": "红果",   "更新季数": 3, "总集数": 90,  "最近更新": "2026-11-15"},
    {"剧名": "我的绝美老板娘",   "平台": "快手",   "更新季数": 3, "总集数": 88,  "最近更新": "2026-09-28"},
    {"剧名": "都市之最强狂兵",   "平台": "抖音",   "更新季数": 2, "总集数": 72,  "最近更新": "2026-08-18"},
    {"剧名": "萌宝来袭",         "平台": "红果",   "更新季数": 2, "总集数": 66,  "最近更新": "2026-07-30"},
    {"剧名": "重生之商海沉浮",   "平台": "腾讯视频", "更新季数": 1, "总集数": 60,  "最近更新": "2026-06-12"},
]

SEASON_KEY = "更新季数"
NAME_KEY = "剧名"


def display_width(text: str) -> int:
    """计算字符串的终端显示宽度（中文等全角字符占 2 格）。"""
    width = 0
    for ch in str(text):
        if unicodedata.east_asian_width(ch) in ("F", "W"):
            width += 2
        else:
            width += 1
    return width


def pad(text, width: int, align: str = "left") -> str:
    """按显示宽度补齐空格，align: left / right / center。"""
    text = str(text)
    gap = max(0, width - display_width(text))
    if align == "right":
        return " " * gap + text
    if align == "center":
        left = gap // 2
        return " " * left + text + " " * (gap - left)
    return text + " " * gap


def to_int(value, default=0) -> int:
    """把输入值宽松地转成整数（兼容 '6季'、' 5 ' 等写法）。"""
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(value)
    if value is None:
        return default
    digits = "".join(ch for ch in str(value) if ch.isdigit() or ch == "-")
    try:
        return int(digits)
    except ValueError:
        return default


def load_data(path: str):
    """从 CSV 或 JSON 文件读取数据，自动识别字段名。"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".json":
        with open(path, "r", encoding="utf-8-sig") as f:
            raw = json.load(f)
        # 兼容 {"data": [...]} 或直接 [...]
        if isinstance(raw, dict):
            for key in ("data", "list", "items", "records"):
                if isinstance(raw.get(key), list):
                    raw = raw[key]
                    break
        if not isinstance(raw, list):
            raise ValueError("JSON 顶层需为数组，或包含 data/list/items/records 数组字段")
        records = raw
    elif ext in (".csv", ".tsv", ".txt"):
        delimiter = "\t" if ext == ".tsv" else ","
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            records = list(csv.DictReader(f, delimiter=delimiter))
    else:
        raise ValueError(f"不支持的文件类型：{ext}（支持 .csv / .tsv / .json）")

    # 字段名别名兼容
    aliases = {
        NAME_KEY: ["剧名", "名称", "name", "title", "短剧", "短剧名"],
        SEASON_KEY: ["更新季数", "季数", "seasons", "season", "season_count", "更新季"],
    }
    normalized = []
    for row in records:
        item = {}
        for std_key, candidates in aliases.items():
            value = None
            for cand in candidates:
                if cand in row and str(row[cand]).strip() != "":
                    value = row[cand]
                    break
            if value is None and std_key == NAME_KEY:
                raise ValueError(f"数据缺少剧名字段：{row}")
            if value is None and std_key == SEASON_KEY:
                value = 0
            item[std_key] = value
        # 其余字段原样保留
        for k, v in row.items():
            if k not in item and k not in aliases[SEASON_KEY] + aliases[NAME_KEY]:
                item[k] = v
        item[SEASON_KEY] = to_int(item[SEASON_KEY])
        normalized.append(item)
    return normalized


def rank_items(items, min_seasons: int = 0):
    """过滤并按更新季数降序排序，返回带名次的列表（并列同名次）。"""
    items = [it for it in items if it[SEASON_KEY] >= min_seasons]
    # 主排序：更新季数降序；并列时按剧名稳定排序，保证结果可复现
    items.sort(key=lambda it: (-it[SEASON_KEY], str(it[NAME_KEY])))
    ranked = []
    prev_seasons = None
    current_rank = 0
    for idx, it in enumerate(items, start=1):
        if it[SEASON_KEY] != prev_seasons:
            current_rank = idx
            prev_seasons = it[SEASON_KEY]
        ranked.append({"名次": current_rank, **it})
    return ranked


def build_table(ranked, show_bar: bool = True):
    """生成对齐的文本表格。"""
    headers = ["名次", "剧名", "更新季数"]
    if show_bar:
        headers.append("季数占比")
    extra_keys = []
    for it in ranked:
        for k in it:
            if k not in ("名次", NAME_KEY, SEASON_KEY) and k not in extra_keys:
                extra_keys.append(k)
    headers.extend(extra_keys)

    rows = []
    max_seasons = max((it[SEASON_KEY] for it in ranked), default=1) or 1
    for it in ranked:
        row = {
            "名次": f"第{it['名次']}名",
            "剧名": str(it[NAME_KEY]),
            "更新季数": f"{it[SEASON_KEY]} 季",
        }
        if show_bar:
            filled = round(it[SEASON_KEY] / max_seasons * 20)
            row["季数占比"] = "█" * filled + "░" * (20 - filled)
        for k in extra_keys:
            row[k] = str(it.get(k, ""))
        rows.append(row)

    # 计算每列宽度（按显示宽度）
    widths = []
    for h in headers:
        w = display_width(h)
        for r in rows:
            w = max(w, display_width(r[h]))
        widths.append(w)

    aligns = []
    for h in headers:
        aligns.append("right" if h in ("名次", "更新季数") else "left")

    line_top = "┌" + "┬".join("─" * (w + 2) for w in widths) + "┐"
    line_mid = "├" + "┼".join("─" * (w + 2) for w in widths) + "┤"
    line_bot = "└" + "┴".join("─" * (w + 2) for w in widths) + "┘"

    def fmt(cells):
        return "│ " + " │ ".join(pad(c, w, a) for c, w, a in zip(cells, widths, aligns)) + " │"

    lines = [line_top, fmt(headers), line_mid]
    lines.extend(fmt([r[h] for h in headers]) for r in rows)
    lines.append(line_bot)
    return "\n".join(lines)


def export_csv(ranked, path: str):
    """把排行榜导出为 UTF-8-SIG 的 CSV（Excel 打开不乱码）。"""
    fields = ["名次", NAME_KEY, SEASON_KEY]
    for it in ranked:
        for k in it:
            if k not in fields:
                fields.append(k)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for it in ranked:
            writer.writerow({k: it.get(k, "") for k in fields})


def main():
    parser = argparse.ArgumentParser(description="短剧更新季数排行榜（按更新季数从大到小排序）")
    parser.add_argument("-i", "--input", help="输入数据文件（.csv / .tsv / .json），不传则用内置示例数据")
    parser.add_argument("-o", "--output", help="导出排行榜到 CSV 文件")
    parser.add_argument("-n", "--top", type=int, default=0, help="只显示前 N 名（0 表示全部）")
    parser.add_argument("--min-seasons", type=int, default=0, help="只统计更新季数不少于该值的短剧")
    parser.add_argument("--no-bar", action="store_true", help="不显示季数占比条形图")
    args = parser.parse_args()

    data = load_data(args.input) if args.input else SAMPLE_DATA
    ranked = rank_items(data, min_seasons=args.min_seasons)

    if args.top > 0:
        ranked = ranked[: args.top]

    if not ranked:
        print("没有符合条件的短剧数据。")
        return

    print(f"\n短剧更新季数排行榜（共 {len(ranked)} 部，按更新季数从大到小排序）\n")
    print(build_table(ranked, show_bar=not args.no_bar))

    # 简单汇总
    total = sum(it[SEASON_KEY] for it in ranked)
    avg = total / len(ranked)
    most = ranked[0][SEASON_KEY]
    champions = [str(it[NAME_KEY]) for it in ranked if it[SEASON_KEY] == most]
    print(f"\n冠军（{most} 季）：{'、'.join(champions)}")
    print(f"季数合计：{total} 季    平均：{avg:.1f} 季/部")

    if args.output:
        export_csv(ranked, args.output)
        print(f"\n已导出：{os.path.abspath(args.output)}")


if __name__ == "__main__":
    main()
