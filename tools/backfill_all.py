#!/usr/bin/env python3
"""回刷全部笔记的历史曲线：给缺失的时间格补点。

规则见 backfill_history.py：
  缺失格先取前一点的值，等后一点出现后改为前后两点均值，
  补点带 "补": true，站点渲染成虚线。

用法：
  python3 tools/backfill_all.py            # 实际写入
  python3 tools/backfill_all.py --dry-run  # 只看会改什么
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backfill_history import fill_file   # noqa: E402

ROOT = "/home/ubuntu/xhs_up_supervisor"
DATA_ROOT = os.path.join(ROOT, "data")
TZ = timezone(timedelta(hours=8))


def main():
    dry = "--dry-run" in sys.argv
    now = datetime.now(TZ)
    total_files = 0
    total_points = 0
    touched = []

    for blogger in sorted(os.listdir(DATA_ROOT)):
        bdir = os.path.join(DATA_ROOT, blogger)
        if not os.path.isdir(bdir):
            continue
        mf_path = os.path.join(bdir, "笔记时间清单.json")
        try:
            manifest = json.load(open(mf_path, encoding="utf-8")).get("笔记", {})
        except Exception:
            manifest = {}

        # folder -> 发布时间，用来判断该用多粗的粒度
        pub_by_folder = {}
        for _nid, rec in manifest.items():
            f = rec.get("folder")
            if f:
                pub_by_folder[f] = rec.get("publishTime", "")

        for entry in sorted(os.listdir(bdir)):
            hp = os.path.join(bdir, entry, "数据", "历史.json")
            if not os.path.isfile(hp):
                continue
            pub = pub_by_folder.get(entry, "")
            if not pub:
                # 清单里没有就退回用数据.json 的发布时间
                try:
                    meta = json.load(open(os.path.join(bdir, entry, "数据", "数据.json"),
                                          encoding="utf-8"))
                    pub = meta.get("发布时间", "")
                except Exception:
                    pub = ""

            if dry:
                from backfill_history import (bucket_hours_for, fill_history)
                try:
                    hist = json.load(open(hp, encoding="utf-8"))
                except Exception:
                    continue
                if not hist:
                    continue
                bh = bucket_hours_for(pub, now=now, tz=TZ)
                new, added, itp = fill_history(hist, bh, now=now, tz=TZ)
                if added or itp:
                    touched.append((blogger, entry, added, itp, bh))
                    total_points += added
                    total_files += 1
            else:
                changed, itp = fill_file(hp, now=now, tz=TZ, publish_time=pub)
                if changed:
                    touched.append((blogger, entry, "-", itp, None))
                    total_files += 1

    for blogger, entry, added, itp, bh in touched:
        print(f"  {blogger}/{entry[:44]}  新增{added} 补点{itp}")

    print()
    print(("DRY-RUN " if dry else "") +
          f"files={total_files} points_added={total_points}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
