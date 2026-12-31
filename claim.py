"""Records a claimed page in found.json after proving it. First valid claim for a page wins.

Usage: python claim.py BOOK.bin --page K --c C --by NAME          (an email claim, run by the author)
       python claim.py BOOK.bin --issue                            (in the GitHub workflow: reads ISSUE_BODY, ISSUE_USER)
Prints one line (never an @mention) for the reply and exits 0 if found.json changed, 2 if the page was already found, 1 if rejected.
"""
import hashlib
import json
import os
import pathlib
import re
import sys
import time

from pages import HERE, manifest, number, page_bytes, proven, sha

a = sys.argv[1:]
book = pathlib.Path(a[0]).read_bytes()
m = manifest()
assert sha(book) == m["sha256"]["book"], "book.bin is not the official book"
if "--issue" in a:
    body, by, issue = os.environ.get("ISSUE_BODY", "")[:2000], os.environ["ISSUE_USER"], int(os.environ["ISSUE_NUMBER"])
    pg = re.search(r"^\s*page\s*:\s*(\d{1,6})\s*$", body, re.I | re.M)
    cc = re.search(r"^\s*c\s*:\s*(\d{1,12})\s*$", body, re.I | re.M)
    if not (pg and cc):
        print("I couldn't find a page number and a c in this issue. Please use the button on the page, which fills them in.")
        sys.exit(1)
    k, c = int(pg.group(1)), int(cc.group(1))
    via = "github"
    kk = re.search(r"^\s*key\s*:\s*([0-9a-f]{32})\s*$", body, re.M)    # the finder's second secret, if the find was sent first
    h2 = hashlib.sha256(kk.group(1).encode()).hexdigest() if kk else None
else:
    k, c, by = int(a[a.index("--page") + 1]), int(a[a.index("--c") + 1]), a[a.index("--by") + 1]
    issue = 10 ** 9                                  # email claims rank after any GitHub claim already recorded
    via, h2 = "email", None

fj = HERE / "found.json"
found = json.loads(fj.read_text()) if fj.exists() else []
if not (0 <= k < m["pages"] and 0 < c < 1 << 32) or not proven(*number(k, page_bytes(book, k), c)):
    print(f"Page {k} with c = {c} is not a proven prime, so it can't be recorded. Please copy the numbers again.")
    sys.exit(1)
# A find sent from the join page counts from the moment it was sent, even before names.yml records it, so nobody
# can copy it from the public topic into an issue and get there first.
topic = HERE / "messages.jsonl"
opened = os.environ.get("ISSUE_CREATED", "")
if "--issue" in a and topic.exists() and opened:
    from datetime import datetime
    t_issue, tried = datetime.fromisoformat(opened.replace("Z", "+00:00")).timestamp(), set()
    for line in topic.read_text(errors="replace").splitlines()[:200000]:
        try:
            e = json.loads(line)
            sent = json.loads(str(e.get("message", ""))[:1000])
            if not (e.get("event") == "message" and type(e.get("time")) is int and e["time"] <= t_issue and sent.get("page") == k
                    and type(sent.get("c")) is int and 0 < sent["c"] < 1 << 32 and sent["c"] not in tried and len(tried) < 20):
                continue
            tried.add(sent["c"])                     # at most 20 proofs, so copies flooding the topic can't stall a claim
            if proven(*number(k, page_bytes(book, k), sent["c"])):
                if h2 and sent.get("h2") == h2:
                    break                            # the same finder, moving their find to GitHub
                print(f"Page {k} checks out, but someone found it first and sent it from the join page. Every unfound page is still open: find another!")
                sys.exit(2)
        except (ValueError, AttributeError, TypeError):
            continue
for f in found:
    if f["page"] == k and h2 and f.get("by") == "visitor" and f.get("h2") == h2:
        found.remove(f)                              # the finder's own unsigned find, now signed through GitHub
        break
    if f["page"] == k:
        if f.get("issue", 0) <= issue:               # the earliest claim wins, however the runs finish
            print(f"Page {k} checks out, but {f['by']} claimed it first. Every unfound page is still open: find another!")
            sys.exit(2)
        found.remove(f)
        if f.get("issue", 10 ** 9) < 10 ** 9:       # tell the later claim, recorded a moment ago, that it lost the race
            (HERE / "replaced.txt").write_text(f"{f['issue']}\nPage {k} went to an earlier claim, issue #{issue}, which was "
                                               "checked at the same moment. Sorry! Every unfound page is still open: find another!\n")
        break
found.append({"page": k, "c": c, "by": by, "via": via, "issue": issue, "t": int(time.time())})      # t: so the site can show the newest first
found.sort(key=lambda f: f["page"])
fj.write_text(json.dumps(found, indent=0) + "\n")
print(f"Proven and recorded: page {k} is yours, {by}. {len(found):,} of {m['pages']:,} pages found.")
