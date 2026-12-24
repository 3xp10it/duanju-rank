# -*- coding: utf-8 -*-
"""根据 短剧季数.json 生成 README.md：展示更新季数 >= 8 的榜单，含第一季链接。"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
MIN_SEASONS = 8
BASE = "https://hongguoduanju.com/detail?series_id="

rows = [r for r in json.load(open(os.path.join(HERE, "短剧季数.json"), encoding="utf-8"))
        if int(r["更新季数"]) >= MIN_SEASONS]
# 名次沿用全量榜单的并列规则
all_rows = json.load(open(os.path.join(HERE, "短剧季数.json"), encoding="utf-8"))
rank, prev, prev_rank = {}, None, 0
for i, r in enumerate(all_rows, 1):
    s = int(r["更新季数"])
    if s != prev:
        prev_rank, prev = i, s
    rank[r["剧名"]] = prev_rank

lines = [
    "# 短剧排行榜",
    "",
    "按更新季数从大到小排行（红果短剧，2026-12-16 统计）。",
    "",
    "| 名次 | 剧名 | 更新季数 | 第一季链接 |",
    "|---:|---|---:|---|",
]
for r in rows:
    fid = r.get("第一季ID")
    link = f"[第一季]({BASE}{fid})" if fid else "—"
    lines.append(f"| {rank.get(r['剧名'], '')} | {r['剧名'].replace('|', chr(92) + '|')} | {r['更新季数']} | {link} |")

open(os.path.join(HERE, "README.md"), "w", encoding="utf-8").write("\n".join(lines) + "\n")
print("rows", len(rows))
print("\n".join(lines[:12]))
print("...")
print("\n".join(lines[-3:]))
