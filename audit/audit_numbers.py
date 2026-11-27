#!/usr/bin/env python3
"""Regenerates every number of the claim audit (Sections 4, 6 and 7 of the paper)
from the files in this directory. Python standard library only.

Usage: python3 audit_numbers.py            (prints the numbers, writes audit_numbers.json)
"""
import collections
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ORDER = ["unreadable", "none_stated", "prototype_demo", "single_case", "simulation",
         "measured_one_provider", "measured_multi_provider", "formal"]

# Not peer reviewed: preprint servers, repositories, and non-article types.
NONPEER_VENUE = re.compile(r"zenodo|arxiv|ssrn|research square|preprints?\.org|techrxiv|osf|figshare", re.I)
NONPEER_TYPE = {"preprint", "dissertation", "conference-abstract", "dataset", "software", "other"}
SUSPECT = re.compile(r"interantional|world journal of advanced|"
                     r"international journal of (scientific research|advanced research in|"
                     r"emerging trends|computer applications|science and research)|"
                     r"journal of computer science and technology stu", re.I)


def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def kappa(pairs):
    n = len(pairs)
    po = sum(a == b for a, b in pairs) / n
    ma = collections.Counter(a for a, _ in pairs)
    mb = collections.Counter(b for _, b in pairs)
    pe = sum(ma[c] / n * mb[c] / n for c in set(ma) | set(mb))
    return (po - pe) / (1 - pe) if pe < 1 else 1.0, sum(a == b for a, b in pairs)


def main():
    works = {w["id"]: w for w in load("works.jsonl")}
    screen = {s["id"]: s for s in load("screening.jsonl")}
    codes = collections.defaultdict(list)
    for c in load("fulltext_codes.jsonl"):
        codes[c["id"]].append(c)
    double = set(json.load(open(os.path.join(HERE, "double_coded.json"))))
    pv = json.load(open(os.path.join(HERE, "predatory_venues.json")))

    def grey(w):
        v = w.get("venue_openalex") or ""
        return bool(NONPEER_VENUE.search(v)) or w.get("type") in NONPEER_TYPE or bool(SUSPECT.search(v))

    def predatory(w):
        v = (w.get("venue") or "").strip().lower()
        d = (w.get("doi") or "").lower()
        return any(v.startswith(x["name"].lower()) for x in pv["exact_journal_names"]) or \
            any(x["prefix"] in d for x in pv["doi_prefixes"])

    src = collections.Counter(s for w in works.values() for s in w["sources"])
    screened = [i for i, w in works.items() if w["prefilter"] == "screened"]
    dec = collections.Counter(screen[i]["decision"] for i in screened)
    inc = {i for i in screened if screen[i]["decision"] == "include"}
    peer = {i for i in inc if not grey(works[i])}
    pred = {i for i in peer if predatory(works[i])}
    eligible = peer - pred

    final = {i: max(v, key=lambda c: ORDER.index(c["validation"]) if c["validation"] in ORDER else 0)
             for i, v in codes.items()}
    read = {i for i in final if i in eligible}
    conf = {i for i in read if final[i]["decision"] == "include" and final[i]["validation"] != "unreadable"}
    unread = eligible - set(final)
    val = collections.Counter(final[i]["validation"] for i in conf)
    multi = [i for i in conf if final[i]["validation"] == "measured_multi_provider"]
    up = down = out = 0
    for i in read:
        if i not in conf:
            out += 1
            continue
        a = ORDER.index(screen[i]["validation"]) if screen[i]["validation"] in ORDER else -1
        b = ORDER.index(final[i]["validation"])
        up += b > a
        down += b < a
    line = {i for i in conf if set(works[i]["sources"]) & {"research_line", "research_line_collaborators"}}

    def publisher(i):
        d = works[i].get("doi") or ""
        return {"10.1007": "Springer", "10.1504": "Inderscience", "10.5220": "SciTePress"}.get(d.split("/")[0], "other")

    # double-coded subsample: the records still eligible after the predatory screen
    dpairs = [codes[i][:2] for i in double if i in codes and len(codes[i]) >= 2 and i not in pred]
    agree = {}
    for field in ("decision", "validation", "n_providers", "margin"):
        k, a = kappa([(str(x[field]), str(y[field])) for x, y in dpairs])
        agree[field] = {"agree": a, "of": len(dpairs), "kappa": round(k, 2)}

    R = {
        "works": len(works), "per_source": dict(sorted(src.items())),
        "screened": len(screened), "set_aside_by_prefilter": len(works) - len(screened),
        "screening": dict(sorted(dec.items())), "not_peer_reviewed": len(inc - peer), "predatory_or_hijacked": len(pred),
        "eligible": len(eligible), "read_in_full": len(read), "confirmed_claims": len(conf),
        "excluded_in_full_text": len(read) - len(conf),
        "recoded": up + down + out, "raised": up, "lowered": down, "excluded": out,
        "validation": {k: val.get(k, 0) for k in ORDER if k != "unreadable"},
        "multi_provider": len(multi), "multi_provider_pct": round(100 * len(multi) / len(conf), 1),
        "multi_by_provider_count": dict(sorted(collections.Counter(final[i]["n_providers"] for i in multi).items())),
        "multi_at_abstract_level": sum(1 for i in conf if screen[i]["validation"] == "measured_multi_provider"),
        "margin": dict(sorted(collections.Counter(final[i]["margin"] for i in conf).items())),
        "from_research_line": len(line),
        "multi_in_research_line": sum(1 for i in multi if i in line),
        "multi_elsewhere": f"{sum(1 for i in multi if i not in line)} of {len(conf) - len(line)}",
        "unread": len(unread), "unread_by_publisher": dict(sorted(collections.Counter(publisher(i) for i in unread).items())),
        "double_coded": agree,
    }
    json.dump(R, open(os.path.join(HERE, "audit_numbers.json"), "w"), indent=1)
    for k, v in R.items():
        print(f"{k:26s} {v}")


if __name__ == "__main__":
    main()
