"""Inventory archives for direct exchange notices, filings and official timed releases."""

import html
import json
from pathlib import Path
import re
import sys
from .archive import get, digest


def audit():
    report = {}
    site = "https://status.exchange.coinbase.com"
    urls = [
        site + "/api/v2/incidents.json?page=1",
        site + "/api/v2/incidents.json?page=2",
        site + "/history/2024-06-01.json",
        site + "/history/2024-06.json",
        site + "/history/2024-06-01",
        site + "/incidents/rm9kg1y6lsk0.json",
        site + "/history?page=9",
        "https://status.kraken.com/history?page=9",
    ]
    for url in urls:
        row = {"url": url}
        report[url] = row
        try:
            body, _ = get(url, 6000000)
            row["sha256"] = digest(body)
            row["status"] = "retrieved"
            if body.lstrip().startswith((b"{", b"[")):
                x = json.loads(body)
                inc = x.get("incidents", []) if isinstance(x, dict) else x
                row["keys"] = list(x)[:12] if isinstance(x, dict) else []
                row["count"] = len(inc)
                if inc:
                    row["first_last_created"] = [
                        inc[0].get("created_at"),
                        inc[-1].get("created_at"),
                    ]
                    row["sample_id"] = inc[0].get("id")
                    row["keys_one"] = list(inc[0])[:30]
                    row["update_keys"] = list(
                        (inc[0].get("incident_updates") or [{}])[0]
                    )
                    row["month_candidates"] = (
                        inc[0] if not inc[0].get("incident_updates") else None
                    )
            else:
                text = body.decode(errors="replace")
                row["history_attributes"] = sorted(
                    set(
                        re.findall(
                            r'(?:data-[\w-]*(?:month|year|endpoint|history|url|path)[\w-]*)=["\'][^"\']{1,160}["\']',
                            text,
                            re.I,
                        )
                    )
                )[:25]
                row["history_scripts"] = [
                    u
                    for u in re.findall(r'<script[^>]+src=["\']([^"\']+)', text)
                    if "status" in u or "history" in u
                ][:5]
                row["history_literals"] = sorted(
                    set(re.findall(r'/history[^\s"\'<>]{0,80}', text))
                )[:25]
                row["public_page_fields"] = sorted(
                    set(re.findall(r"(?:data-[\w-]+|window\.[\w]+)(?==|\s*=)", text))
                )[:160]
                row["historic_literals"] = list(
                    dict.fromkeys(
                        re.findall(
                            r"""["']([^"'\n]{0,50}(?:incident_history|incident-history|incidents_by|incident-history|unresolved_incidents|historical_incidents|history_api)[^"'\n]{0,60})["']""",
                            text,
                            re.I,
                        )
                    )
                )[:15]
                scripts = row["history_scripts"]
                snippets = []
                for src in scripts:
                    try:
                        js, _ = get(src, 9_000_000)
                        src_text = js.decode(errors="replace")
                        snippets.extend(
                            m[0][:180]
                            for m in re.finditer(
                                r"""["'][^"'\n]{0,40}(?:/incidents|/history|incidents/history|incidents\.json)[^"'\n]{0,65}["']""",
                                src_text,
                            )
                        )
                    except OSError:
                        pass
                row["public_js_routes"] = sorted(set(snippets))[:60]
                row["document_title"] = html.unescape(
                    " ".join(re.findall("<title[^>]*>(.*?)</title>", text, re.S))
                )[:150]
                row["example_paths"] = list(
                    dict.fromkeys(
                        re.findall(
                            r'(?:href=["\'])([^"\']{0,110}(?:incident[s]?/|history/)[^"\']{1,110})',
                            text,
                        )
                    )
                )[:5]
        except (OSError, ValueError, TypeError) as e:
            row["error"] = str(e)
    sec = "https://data.sec.gov/submissions/CIK0001679788.json"
    r = {"url": sec, "series": []}
    report["sec_coinbase"] = r
    try:
        body, _ = get(sec, 6000000)
        j = json.loads(body)["filings"]
        files = [(sec, j["recent"], digest(body))]
        for f in j.get("files", []):
            if f["filingTo"] >= "2023-01-01" and f["filingFrom"] < "2026-12-01":
                url = sec.rsplit("/", 1)[0] + "/" + f["name"]
                b, _ = get(url, 8000000)
                files.append((url, json.loads(b), digest(b)))
        rows = []
        for url, x, sha in files:
            r["series"].append({"url": url, "sha256": sha})
            rows.extend(
                dict(
                    accept=a,
                    day=d,
                    form=form,
                    url="https://www.sec.gov/Archives/edgar/data/1679788/"
                    + acc.replace("-", "")
                    + "/"
                    + doc,
                )
                for a, d, form, acc, doc in zip(
                    *(
                        x[k]
                        for k in (
                            "acceptanceDateTime",
                            "filingDate",
                            "form",
                            "accessionNumber",
                            "primaryDocument",
                        )
                    )
                )
                if "2023-01-01" <= d < "2026-12-01"
                and form in ("8-K", "8-K/A", "10-K", "10-Q")
            )
        r["observations"] = sorted(rows, key=lambda a: a["accept"])
        r["status"] = (
            "Acceptance times and immutable accessions, first public dissemination time unverified."
        )
    except (OSError, KeyError, ValueError) as e:
        r["error"] = str(e)
    return report


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(json.dumps(audit(), indent=2) + "\n")
