#!/usr/bin/env python3
"""Sync CET-6 vocab words from the Google Doc 'Ge 的单词本' into the website's data.json.

The Doc is read-only: this script never writes to it. It parses every Group
table into the canonical format, then merges ONLY genuinely new words into
data.json. Existing words -- and their review progress (iv / due / streak /
mastered / reviews) -- are never touched. A word whose meaning changed in the
Doc is reported, not overwritten.

Canonical word format (one entry per Doc table row):
    {"group": 1, "date": "2026-11-18", "word": "benefit",
     "ipa": "/'benIfIt/", "meaning": "n./v. 利益；好处",
     "collocation": "benefit from（有利于）", "mistake": "有利于",
     "blank": false, "status": "wrong", "reviewCount": 1}

`mistake` keeps the raw cell text. `status` is derived:
  wrong                      -- wrote a wrong meaning (mistake = what he wrote)
  blank                      -- cell is "（空白）"
  self-corrected             -- "自查改正" / "划掉重写后答对"
  self-corrected-still-wrong -- "正分（划掉重写后仍错）"

Usage (GitHub Actions, with a service-account key):
  python scripts/sync_gdoc.py --sa-key sa-key.json --doc-id <id> --data data.json
Local test (no Google credentials needed -- uses a saved documents.get response):
  python scripts/sync_gdoc.py --doc-json /tmp/gdoc_vocab.json --data data.json --dry-run
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python < 3.9
    ZoneInfo = None

DOC_ID_DEFAULT = "1myauycwVsu2nEXbc49uPWUmdywj8OeqtWz7X5PBB4ro"
HEADER = ["日期", "单词", "音标", "词性 / 中文意思", "常见搭配", "默写错误", "复习次数"]
GROUP_RE = re.compile(r"Group\s*(\d+)\s*[（(](\d{4}-\d{2}-\d{2})[)）]")
POS = re.compile(r"^(?:[a-z]+\.)+(?:/[a-z]+\.)*\s*")
BLANK_MARK = "（空白）"
SELF_CORRECTED = {"自查改正", "划掉重写后答对"}
SELF_WRONG = "正分（划掉重写后仍错）"


def today_shanghai():
    tz = ZoneInfo("Asia/Shanghai") if ZoneInfo else None
    return datetime.now(tz).date() if tz else datetime.now().date()


def para_text(p):
    return "".join(el.get("textRun", {}).get("content", "")
                   for el in p.get("elements", []))


def cell_text(cell):
    return "".join(para_text(c["paragraph"])
                   for c in cell.get("content", []) if "paragraph" in c).strip()


def glosses(defstr):
    """Accepted Chinese glosses from a '词性/中文意思' cell (same as extract_data.py)."""
    out = []
    for part in re.split(r"[；;]", defstr):
        p = part.strip()
        p = POS.sub("", p)
        p = POS.sub("", p)
        if not p:
            continue
        out.append(p)
        m = re.match(r"^(.*?)[（(](.*?)[)）]$", p)  # 一打（十二个） -> 一打 + 十二个
        if m:
            a, b = m.group(1).strip(), m.group(2).strip()
            if a:
                out.append(a)
            if b:
                out.append(b)
    seen, res = set(), []
    for g in out:
        if g not in seen:
            seen.add(g)
            res.append(g)
    return res


def parse_document(doc):
    """Parse a documents.get response into the canonical format. Pure function."""
    content = doc.get("body", {}).get("content", [])
    words, failed = [], []
    group_dates = {}
    cur_group, cur_date = None, None
    for el in content:
        if "paragraph" in el:
            m = GROUP_RE.match(para_text(el["paragraph"]).strip())
            if m:
                cur_group, cur_date = int(m.group(1)), m.group(2)
        elif "table" in el:
            if cur_group is None:
                failed.append({"reason": "table without preceding Group heading"})
                continue
            rows = el["table"].get("tableRows", [])
            for r in rows:
                cells = [cell_text(c) for c in r.get("tableCells", [])]
                if cells == HEADER:
                    continue  # header row
                if len(cells) != 7:
                    failed.append({"group": cur_group, "row": cells,
                                   "reason": "%d cells, expected 7" % len(cells)})
                    continue
                date, w, ipa, meaning, col, err, cnt = [c.strip() for c in cells]
                if not w:
                    failed.append({"group": cur_group, "row": cells,
                                   "reason": "empty word"})
                    continue
                try:
                    reviews = int(cnt)
                except ValueError:
                    failed.append({"group": cur_group, "word": w,
                                   "reason": "reviewCount not a number: %r" % cnt})
                    continue
                if err == BLANK_MARK:
                    blank, status = True, "blank"
                elif err in SELF_CORRECTED:
                    blank, status = False, "self-corrected"
                elif err == SELF_WRONG:
                    blank, status = False, "self-corrected-still-wrong"
                else:
                    blank, status = False, "wrong"
                words.append({"group": cur_group, "date": date or cur_date, "word": w,
                              "ipa": ipa, "meaning": meaning, "collocation": col,
                              "mistake": err, "blank": blank, "status": status,
                              "reviewCount": reviews})
            group_dates[cur_group] = cur_date
    return {"total": len(words), "groups": len(group_dates),
            "groupDates": {str(k): v for k, v in sorted(group_dates.items())},
            "words": words, "failed": failed}


def to_site_word(c, due):
    """Map one canonical word to the website's data.json word schema."""
    return {"w": c["word"], "ipa": c["ipa"], "def": c["meaning"],
            "answers": glosses(c["meaning"]), "col": c["collocation"],
            "err": "" if c["blank"] else c["mistake"],
            "blank": c["blank"], "date": c["date"], "reviews": c["reviewCount"],
            "grp": c["group"], "iv": 1, "due": due, "streak": 0, "mastered": False}


def merge(site, canon_words, due):
    """Append only new words. Returns (added, duplicates, changed)."""
    existing = {w["w"].lower(): w for w in site.get("words", [])}
    added, duplicates, changed = [], 0, []
    for c in canon_words:
        old = existing.get(c["word"].lower())
        if old is None:
            site["words"].append(to_site_word(c, due))
            added.append(c["word"])
        else:
            duplicates += 1
            diffs = {f: {"doc": new, "site": old.get(f)}
                     for f, new in (("ipa", c["ipa"]), ("def", c["meaning"]),
                                    ("col", c["collocation"]))
                     if (old.get(f) or "") != new}
            if diffs:
                changed.append({"word": c["word"], "diffs": diffs})
    return added, duplicates, changed


def fetch_document(sa_key, doc_id):
    from googleapiclient.discovery import build
    scopes = ["https://www.googleapis.com/auth/documents.readonly"]
    if sa_key:
        from google.oauth2 import service_account
        creds = service_account.Credentials.from_service_account_file(
            sa_key, scopes=scopes)
    else:
        # Application Default Credentials, e.g. GitHub Actions workload identity
        import google.auth
        creds, _ = google.auth.default(scopes=scopes)
    svc = build("docs", "v1", credentials=creds)
    return svc.documents().get(documentId=doc_id).execute()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sa-key", help="service-account JSON key file")
    ap.add_argument("--doc-id", default=DOC_ID_DEFAULT)
    ap.add_argument("--doc-json", help="saved documents.get response (local test)")
    ap.add_argument("--data", required=True, help="website data.json path")
    ap.add_argument("--dump-canonical", help="write canonical export JSON here")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.doc_json:
        doc = json.load(open(args.doc_json, encoding="utf-8"))
    else:
        # Live read: service-account key file, or Application Default
        # Credentials when --sa-key is omitted (GitHub Actions workload identity).
        doc = fetch_document(args.sa_key, args.doc_id)

    parsed = parse_document(doc)
    now = today_shanghai()
    report = {"syncedAt": now.isoformat(),
              "source": {"title": doc.get("title"), "documentId": args.doc_id},
              "docTotal": parsed["total"], "docGroups": parsed["groups"],
              "groupDates": parsed["groupDates"],
              "failed": parsed["failed"]}

    if args.dump_canonical:
        canon = {"generated": now.isoformat(), "source": report["source"],
                 "total": parsed["total"], "groups": parsed["groups"],
                 "groupDates": parsed["groupDates"], "words": parsed["words"]}
        with open(args.dump_canonical, "w", encoding="utf-8") as f:
            json.dump(canon, f, ensure_ascii=False, indent=1)
        print("canonical export:", args.dump_canonical, parsed["total"], "words")

    site = json.load(open(args.data, encoding="utf-8"))
    due = (now + timedelta(days=1)).isoformat()
    added, duplicates, changed = merge(site, parsed["words"], due)
    report.update({"added": len(added), "addedWords": added,
                   "duplicates": duplicates, "changed": changed,
                   "newTotal": len(site["words"])})

    print(json.dumps({k: v for k, v in report.items()
                      if k not in ("groupDates", "addedWords")},
                     ensure_ascii=False))
    if added:
        print("added words:", ", ".join(added))
    if changed:
        print("changed (NOT overwritten):", json.dumps(changed, ensure_ascii=False))
    if parsed["failed"]:
        print("failed rows:", json.dumps(parsed["failed"], ensure_ascii=False))

    if args.dry_run:
        print("dry-run: no files written")
        return 0

    site["total"] = len(site["words"])
    site["groups"] = max([w.get("grp", 0) for w in site["words"]] or [0])
    site["generated"] = now.isoformat()
    with open(args.data, "w", encoding="utf-8") as f:
        json.dump(site, f, ensure_ascii=False, indent=1)
    report_path = os.path.join(os.path.dirname(os.path.abspath(args.data)),
                               "sync-report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    print("wrote:", args.data, "and", report_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
