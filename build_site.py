#!/usr/bin/env python3
"""Build index.html from template.html + data.json (data embedded inline).

If sync-report.json exists (written by scripts/sync_gdoc.py), it is embedded
as DATA.sync so the site can show the last sync time and counts.
"""
import json, os
BASE = os.path.dirname(os.path.abspath(__file__))
data = json.load(open(os.path.join(BASE, "data.json"), encoding="utf-8"))
rp = os.path.join(BASE, "sync-report.json")
if os.path.exists(rp):
    data["sync"] = json.load(open(rp, encoding="utf-8"))
tpl = open(os.path.join(BASE, "template.html"), encoding="utf-8").read()
assert "//__DATA__" in tpl
html = tpl.replace("//__DATA__", "const DATA = " + json.dumps(data, ensure_ascii=False) + ";", 1)
open(os.path.join(BASE, "index.html"), "w", encoding="utf-8").write(html)
print("index.html:", len(html), "bytes")
