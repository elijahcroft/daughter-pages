"""Records finds sent from the join page without an account, and applies the owner's answers on typed names.

Usage: python names.py BOOK.bin MESSAGES.jsonl     (names.yml: MESSAGES = ntfy.sh's /json?poll=1 output)
       python names.py --answers                    (answers.yml: ISSUE_BODY of an "Answers" issue by the owner)

The join page posts each find by itself, {page, c, h1, h2}, to a public ntfy.sh topic: h1 and h2 are hashes of two
secrets only the finder's browser keeps. A name can follow later as {page, c, sealed, s1}, and a move to GitHub as an
issue carrying s2. "sealed" is the typed name (with its page and c), encrypted in the visitor's browser with the review key's public half (RSA-OAEP, SHA-256), so nobody can read it on the topic or
in this repository. Every claim is proven before it counts, and the earliest valid claim for a page wins. A find
counts at once, unsigned ("visitor"); its sealed name waits in pending.json. Only the owner holds the private
key: the review page decrypts the names on their phone, and their answers come back as an issue they open,
"yes PAGE C NAME" or "no PAGE C" per line. A name is shown only after a yes, and only if it passes clean().
Exit codes: 0 if a file changed, 3 if nothing changed (anything else is an error).
"""
import hashlib
import json
import pathlib
import re
import sys
import unicodedata

from pages import HERE, manifest, number, page_bytes, proven

MAX_MESSAGES = 20000      # new messages examined per run; the cursor moves past each one, so none is examined twice
MAX_PROOFS = 1200         # proofs per run (about 0.35 s each); the rest wait for the next run, still in time order
MAX_PENDING = 2500        # sealed names waiting at once (there are only 2,499 pages)
RESERVED = {"seed", "visitor", "project", "admin", "owner", "openai", "github", "anthropic", "claude", "moderator"}
# Names that can never be shown (the review page flags them too, so the owner isn't offered them). Long, distinctive stems are matched anywhere in the squashed name;
# short ones only as whole words, so that ordinary names (Hancock, Dickens, Cassandra) are not caught.
STEMS = ("fuck", "shit", "cunt", "nigg", "nigga", "faggot", "kike", "chink", "retard", "rapist", "nazi", "hitler",
         "porn", "whore", "slut", "bitch", "pussy", "penis", "vagina", "dildo", "wank", "twat", "bastard", "asshole",
         "jizz", "boob", "heil", "kkk", "isis", "pedo", "molest", "incest", "tranny", "spastic", "elijahcroft")
WORDS = {"fag", "fags", "spic", "cock", "dick", "anal", "anus", "sex", "cum", "tits", "rape", "ass", "kill",
         "hate", "jap", "coon", "gook", "dyke", "nonce", "sexy", "xxx", "88", "1488"}
LEET = str.maketrans("0134578@$!|", "oieastbasil")


def clean(raw):
    """Returns the name as it would be shown, or None. Latin letters (accents allowed), up to 4 digits, spaces and
    . ' - only, so a typed name can never hold an @, a link, markup, an invisible or lookalike letter."""
    if not isinstance(raw, str) or len(raw) > 80:
        return None
    s = " ".join(unicodedata.normalize("NFKC", raw).split())
    if not 1 <= len(s) <= 24:
        return None
    for ch in s:
        if ch in " .'-" or "0" <= ch <= "9":
            continue
        if unicodedata.category(ch).startswith("L") and unicodedata.name(ch, "").startswith("LATIN "):
            continue
        return None                                    # no loose accent marks: real names come precomposed
    cats = [unicodedata.category(ch) for ch in s]
    letters, marks = sum(c[0] == "L" for c in cats), sum(c[0] == "M" for c in cats)
    if letters < 1 or marks > letters or sum(ch.isdigit() for ch in s) > 4 or re.search(r"[.'\-]{2}|\w\.\w{2,}", s):
        return None
    if any(all(c[0] == "M" for c in cats[i:i + 2]) for i in range(len(cats) - 1)):   # one accent per letter at most
        return None
    folded = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch)).lower()
    folded = folded.encode("ascii", "ignore").decode()                             # ß, æ, ø and the like drop out
    squashed = re.sub(r"[^a-z0-9]", "", folded.translate(LEET))
    words = set(re.findall(r"[a-z0-9]+", folded.translate(LEET))) | set(re.findall(r"\d+", folded))
    once = re.sub(r"(.)\1+", r"\1", squashed)                                # "fuuuck" -> "fuck"
    stems = any(t in squashed or (len(set(t)) > 3 and re.sub(r"(.)\1+", r"\1", t) in once) for t in STEMS)
    if squashed in RESERVED or any(w in RESERVED for w in words) or stems or words & WORDS:
        return None
    return s


def load():
    fj = HERE / "found.json"
    return fj, (json.loads(fj.read_text()) if fj.exists() else [])


def save(fj, found):
    found.sort(key=lambda f: f["page"])
    fj.write_text(json.dumps(found, indent=0) + "\n")


def record(book_path, messages_path):
    book, m = pathlib.Path(book_path).read_bytes(), manifest()
    fj, found = load()
    pj = HERE / "pending.json"
    pending = json.loads(pj.read_text()) if pj.exists() else []
    taken, byp = {f["page"] for f in found}, {f["page"]: f for f in found}
    hex_ = lambda v, n: isinstance(v, str) and re.fullmatch(f"[0-9a-f]{{{n}}}", v) is not None
    cj = HERE / "cursor.json"                          # the last message examined, so no message costs twice
    cur = json.loads(cj.read_text()) if cj.exists() else {"time": 0, "ids": []}
    msgs = []
    for line in pathlib.Path(messages_path).read_text(errors="replace").splitlines()[:200000]:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not (isinstance(e, dict) and e.get("event") == "message" and type(e.get("time")) is int):
            continue
        if e["time"] < cur["time"] or (e["time"] == cur["time"] and str(e.get("id")) in cur["ids"]):
            continue
        msgs.append(e)
    msgs.sort(key=lambda e: (e["time"], str(e.get("id", ""))))      # the earliest claim wins
    msgs = msgs[:MAX_MESSAGES]
    added = sealed = rejected = proofs = examined = named = 0
    for e in msgs:
        if proofs >= MAX_PROOFS:
            break                                      # the rest wait for the next run, still in time order
        examined += 1
        t, i = e["time"], str(e.get("id", ""))
        seq = max(cur.get("seq", 0), e["seq"] if type(e.get("seq")) is int else 0)      # the inbox's running number
        cur = {"time": t, "ids": (cur["ids"] if cur["time"] == t else []) + [i], "seq": seq}
        try:
            claim = json.loads(str(e.get("message", ""))[:1000])
            k, c, box, s1 = claim["page"], claim["c"], claim.get("sealed", ""), claim.get("s1", "")
            if type(k) is not int or type(c) is not int or not isinstance(box, str):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            rejected += 1
            continue
        ok_box = re.fullmatch(r"[A-Za-z0-9+/]{342}==", box) is not None and hex_(s1, 32)   # a 2048-bit RSA-OAEP box
        if k in taken:
            # A name added after the find was counted. Only the finder knows s1 (the find carried its hash h1), and
            # h1 is spent by the first valid use, so nobody can copy s1 off the topic and put their own name on it.
            f = byp.get(k)
            if ok_box and f and f["by"] == "visitor" and f["c"] == c and f.get("h1") == hashlib.sha256(s1.encode()).hexdigest():
                del f["h1"]
                named += 1
                if len(pending) < MAX_PENDING:
                    pending.append({"page": k, "c": c, "sealed": box})
                    sealed += 1
            continue                                   # otherwise: already found, by anyone
        if not (0 <= k < m["pages"] and 0 < c < 1 << 32 and c & 1):
            rejected += 1
            continue
        proofs += 1
        if not proven(*number(k, page_bytes(book, k), c)):
            rejected += 1
            continue
        entry = {"page": k, "c": c, "by": "visitor", "t": t}       # t: when it was sent, so the site can show the newest first
        for h in ("h1", "h2"):                         # hashes of the finder's secrets: h1 adds a name, h2 moves to GitHub
            if hex_(claim.get(h), 64):
                entry[h] = claim[h]
        box_only = re.fullmatch(r"[A-Za-z0-9+/]{342}==", box) is not None and "h1" not in entry   # the older page's format
        if box_only or (ok_box and entry.get("h1") == hashlib.sha256(s1.encode()).hexdigest()):
            entry.pop("h1", None)                      # a name sent with the find itself
            if len(pending) < MAX_PENDING:
                pending.append({"page": k, "c": c, "sealed": box})
                sealed += 1
        found.append(entry)
        taken.add(k)
        byp[k] = entry
        added += 1
    print(f"{examined} new messages: {added} finds recorded, {sealed} sealed names waiting, {rejected} rejected.")
    (HERE / "new-names.txt").write_text(" ".join(str(p["page"]) for p in pending[len(pending) - sealed:]))
    if not examined:
        return 3
    cj.write_text(json.dumps(cur) + "\n")
    pj.write_text(json.dumps(sorted(pending, key=lambda p: p["page"]), indent=0) + "\n")
    if added or named:
        save(fj, found)
    return 0


def answers(body):
    """Applies the owner's answers: one line each, "yes PAGE C NAME" or "no PAGE C"."""
    fj, found = load()
    pj = HERE / "pending.json"
    pending = json.loads(pj.read_text()) if pj.exists() else []
    out, before = [], (json.dumps(found), json.dumps(pending))
    for line in body.splitlines()[:200]:
        got = re.fullmatch(r"\s*(yes|no)\s+(\d{1,6})\s+(\d{1,12})(?:\s+(.+?))?\s*", line, re.I)
        if not got:
            continue
        yes, k, c, raw = got.group(1).lower() == "yes", int(got.group(2)), int(got.group(3)), got.group(4) or ""
        f = next((f for f in found if f["page"] == k), None)
        if not f or f["c"] != c or "issue" in f or f.get("via") not in (None, "name") or not (f["by"] == "visitor" or f.get("via") == "name"):
            out.append(f"Page {k}: not a find sent from the join page, so nothing changed.")
            continue
        pending = [p for p in pending if not (p["page"] == k and p["c"] == c)]
        name = clean(raw) if yes else None
        if yes and not name:
            out.append(f"Page {k}: that name isn't allowed (letters, digits, spaces and . ' - only, no rude words), so it stays unsigned.")
        elif yes:
            f["by"], f["via"] = name, "name"
            out.append(f"Page {k}: now shows the name.")
        else:
            f["by"] = "visitor"
            f.pop("via", None)
            out.append(f"Page {k}: stays unsigned.")
    if not out:
        print("I found no answers here. Use the review page, which writes them for you.")
        return 3
    print("\n".join(out))
    if (json.dumps(found), json.dumps(pending)) == before:
        return 3
    save(fj, found)
    pj.write_text(json.dumps(pending, indent=0) + "\n")
    return 0


if __name__ == "__main__":
    import os
    if sys.argv[1:2] == ["--answers"]:
        sys.exit(answers(os.environ.get("ISSUE_BODY", "")[:20000]))
    sys.exit(record(sys.argv[1], sys.argv[2]))
