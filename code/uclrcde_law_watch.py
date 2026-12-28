"""Watch the law (B32 job 3, apccs #626, point 6): once a week,
compare the shipped law with the official text on BC Laws. If one
letter changed, the report names the rule and shows both versions,
and the workflow opens an issue with that report.

The comparison itself opens no network and reads no case: it takes
two plain texts (the shipped one from uclrcde_law_texts, a fresh
one made by uclrcde_law_fetch from the official XML) and compares
them provision by provision. Only fetch_fresh_texts touches the
network, and only when the workflow (or a person) runs it.

Run as a script (the weekly workflow does):
    python3 uclrcde_law_watch.py [--issue-out FILE]
Exit code 0: no change. Exit code 3: the law changed; the issue
text is printed (and written to --issue-out when given).
"""

from __future__ import annotations

import json
import re
import sys
import urllib.request
from datetime import date

import uclrcde_law_fetch as fetch
import uclrcde_law_texts as texts

_XML_URLS = {
    "pcfr": "https://www.bclaws.gov.bc.ca/civix/document/id/complete/statreg/120_2020/xml",
    "fla": "https://www.bclaws.gov.bc.ca/civix/document/id/complete/statreg/11025_00_multi/xml",
}
_PAGE_URLS = {
    "pcfr": texts.PCFR_SOURCE_URL,
    "fla": texts.FLA_SOURCE_URL,
}
_TITLES = {
    "pcfr": "Provincial Court Family Rules, B.C. Reg. 120/2020.",
    "fla": "Family Law Act, SBC 2011, c. 25.",
}
_SHIPPED = {"pcfr": texts.PCFR_TEXT, "fla": texts.FLA_TEXT}
_MONTHS = {name: index + 1 for index, name in enumerate(
    ("January", "February", "March", "April", "May", "June", "July",
     "August", "September", "October", "November", "December"))}


def compare_law(shipped_text: str, fresh_text: str, law: str) -> dict:
    """One law, provision by provision: which rules changed, which
    were added, which are gone. A changed rule carries both
    versions, word for word."""
    shipped = fetch.split_shipped_text(shipped_text, law)
    fresh = fetch.split_shipped_text(fresh_text, law)
    shipped_by = {item["num"]: item["text"] for item in shipped}
    fresh_by = {item["num"]: item["text"] for item in fresh}
    changed = [{"num": num, "shipped": shipped_by[num], "fresh": fresh_by[num]}
               for num in shipped_by
               if num in fresh_by and shipped_by[num] != fresh_by[num]]
    added = [num for num in fresh_by if num not in shipped_by]
    removed = [num for num in shipped_by if num not in fresh_by]
    return {"law": law, "same": len(shipped_by) - len(changed) - len(removed),
            "changed": changed, "added": added, "removed": removed}


def check_laws(fresh_texts: dict) -> dict:
    """Compare both shipped laws with fresh texts. The report says
    whether an issue is needed, and carries the issue's title and
    body: every changed rule named, with both versions."""
    reports = [compare_law(_SHIPPED[law], fresh_texts[law], law)
               for law in ("pcfr", "fla")]
    changed_any = any(r["changed"] or r["added"] or r["removed"] for r in reports)
    lines = []
    names = {"pcfr": "Provincial Court Family Rules", "fla": "Family Law Act"}
    heading = {"pcfr": "Rule", "fla": "Section"}
    for report in reports:
        for item in report["changed"]:
            lines.append(f"## {names[report['law']]}, {heading[report['law']]} {item['num']} — changed")
            lines.append("")
            lines.append("Shipped in the app:")
            lines.append("")
            lines.append(item["shipped"])
            lines.append("")
            lines.append("On BC Laws now:")
            lines.append("")
            lines.append(item["fresh"])
            lines.append("")
        for num in report["added"]:
            lines.append(f"## {names[report['law']]}, {heading[report['law']]} {num} — new on BC Laws, not in the app")
            lines.append("")
        for num in report["removed"]:
            lines.append(f"## {names[report['law']]}, {heading[report['law']]} {num} — in the app, no longer on BC Laws")
            lines.append("")
    title = "The law changed on BC Laws — the shipped law is out of date"
    body = ("The weekly watcher compared the law shipped in the app with the "
            "official text on BC Laws and found a difference. The shipped "
            "law stays as it is until a person updates it; this issue is "
            "the record.\n\n" + "\n".join(lines))
    return {"status": "CHANGED" if changed_any else "NO_CHANGE",
            "issue_needed": changed_any,
            "issue_title": title if changed_any else None,
            "issue_body": body if changed_any else None,
            "reports": reports,
            "checked_on": date.today().isoformat()}


def _current_to(page_html: str) -> str:
    """'current to December 22, 2026' on the BC Laws page -> the
    ISO date, or 'NOT CHECKED' when the page does not say."""
    match = re.search(r"current to ([A-Z][a-z]+) (\d{1,2}), (\d{4})", page_html)
    if not match or match.group(1) not in _MONTHS:
        return "NOT CHECKED"
    return (f"{match.group(3)}-{_MONTHS[match.group(1)]:02d}-"
            f"{int(match.group(2)):02d}")


def fetch_fresh_texts(open_url=None) -> dict:
    """Download the two official XMLs and convert them with the
    same converter that made the shipped texts. open_url is
    injectable for tests; the default reads the page over HTTPS."""
    def get(url: str) -> str:
        if open_url is not None:
            return open_url(url)
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=120) as reply:
            return reply.read().decode("utf-8")

    fresh = {}
    for law in ("pcfr", "fla"):
        xml = get(_XML_URLS[law])
        current_to = _current_to(get(_PAGE_URLS[law]))
        shown = current_to
        if current_to != "NOT CHECKED":
            year, month, day = (int(part) for part in current_to.split("-"))
            month_name = [name for name, index in _MONTHS.items() if index == month][0]
            shown = f"{month_name} {day}, {year}"
        fresh[law] = fetch.law_text_from_xml(xml, law, [
            _TITLES[law],
            f"Full text read from the official consolidation on BC Laws, current to {shown}.",
        ])
    return fresh


def main(argv: list[str]) -> int:
    issue_out = None
    if "--issue-out" in argv:
        issue_out = argv[argv.index("--issue-out") + 1]
    report = check_laws(fetch_fresh_texts())
    print(json.dumps({key: report[key] for key in
                      ("status", "issue_needed", "checked_on")}, indent=2))
    if report["issue_needed"]:
        text = f"{report['issue_title']}\n\n{report['issue_body']}"
        if issue_out:
            with open(issue_out, "w", encoding="utf-8") as handle:
                handle.write(text)
        else:
            print(text)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
