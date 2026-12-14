"""One-pass projections for ECB 010. No input-driven requests or text exports."""
from collections import Counter
from datetime import datetime, UTC
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import re
import sys
import xml.etree.ElementTree as ET

from receive import ORIGIN, URLS, receive


class LimitedTree(ET.TreeBuilder):
    depth = nodes = 0

    def doctype(self, *args):
        raise ValueError("DTD forbidden")

    def start(self, tag, attrib):
        self.depth += 1
        self.nodes += 1
        if self.depth > 48 or self.nodes > 30000 or len(attrib) > 64:
            raise ValueError("structure limit")
        return super().start(tag, attrib)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def pubstamp(value):
    """Only explicit UTC, GMT or numeric offsets. Avoid machine timezone defaults."""
    if not value or len(value) > 80:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)", value):
            dt = datetime.fromisoformat(value)
        elif re.fullmatch(r"(?:[A-Za-z]{3}, +)?\d{1,2} [A-Za-z]{3} \d{4} \d\d:\d\d(?::\d\d)? (?:GMT|UTC|[+-]\d\d:?[0-5]\d)", value):
            if value.endswith(("-0000", "-00:00")):
                return None
            value = re.sub(r"([+-]\d\d):(\d\d)$", r"\1\2", value)
            dt = parsedate_to_datetime(value)
        else:
            return None
        if dt.tzinfo is not None:
            return dt.astimezone(UTC).isoformat()
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def rss(data, media):
    if media not in {"application/rss+xml", "text/xml", "application/xml", "text/rss+xml", "text/html"}:
        raise ValueError("media")
    root = ET.fromstring(data, parser=ET.XMLParser(target=LimitedTree()))
    if root.tag != "rss" or len(root.findall("channel")) != 1:
        raise ValueError("rss channel")
    channel = root.find("channel")
    items = channel.findall("item")
    if not items or len(items) > 3000:
        raise ValueError("item count")

    def one(node, tag):
        fields = node.findall(tag)
        if len(fields) == 1 and not len(fields[0]):
            return (fields[0].text or "").strip()
        return ""

    links = [one(item, "link") for item in items]
    dates = [one(item, "pubDate") for item in items]
    stamps = [s for date in dates if (s := pubstamp(date))]
    offsets = Counter()
    # Do not silently interpret an abbreviation as a rule for a geographic zone.
    local_labels = Counter()
    for date in dates:
        match = re.fullmatch(r"(?:[A-Za-z]{3}, )?(\d{1,2} [A-Za-z]{3} \d{4} \d\d:\d\d:\d\d) (CET|CEST)", date)
        if match:
            try:
                dt = datetime.strptime(match[1], "%d %b %Y %H:%M:%S")
            except ValueError:
                continue
            local_labels[dt.isoformat() + " " + match[2]] += 1
    for date in dates:
        match = re.search(r"(?:GMT|UTC|CET|CEST|Z|[+-]\d\d:?\d\d)$", date)
        offsets[match[0] if match else "other_or_absent"] += 1
    version = root.get("version", "")
    return dict(rss_version=version if re.fullmatch(r"\d\.\d{1,2}", version) else None,
                media_is_xml=media != "text/html",
                channel_has_title=bool(one(channel, "title")),
                channel_link_ecb=one(channel, "link").startswith((ORIGIN + "/", "http://www.ecb.europa.eu/"))
                or one(channel, "link") in (ORIGIN, "http://www.ecb.europa.eu"),
                channel_pubdate_utc=pubstamp(one(channel, "pubDate")),
                channel_build_utc=pubstamp(one(channel, "lastBuildDate")),
                item_count=len(items), titles_present=sum(bool(one(i, "title")) for i in items),
                links_present=sum(bool(link) for link in links), distinct_links=len(set(links) - {""}),
                ecb_https_links=sum(link.startswith(ORIGIN + "/") for link in links),
                pr_date_links=sum(link.startswith(ORIGIN + "/press/pr/date/") for link in links),
                exact_release_link_count=links.count(URLS["release"]),
                pubdates_present=sum(bool(date) for date in dates), pubdate_suffixes=dict(offsets),
                earliest_labeled_local=min(local_labels, default=None),
                latest_labeled_local=max(local_labels, default=None),
                valid_pubdates=len(stamps), missing_or_unresolved=len(items) - len(stamps),
                earliest_utc=min(stamps, default=None), latest_utc=max(stamps, default=None),
                distinct_instants=len(set(stamps)), future_vs_parse=sum(
                    datetime.fromisoformat(s) > datetime.now(UTC) for s in stamps),
                nonincreasing_valid_times=all(a >= b for a, b in zip(stamps, stamps[1:])))


class Release(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.parts = []
        self.attributes = {}
        self.canonical_match = False
        self.canonical_present = False
        self.count = 0
        self.author_tag = False

    def handle_starttag(self, tag, attrs):
        self.count += 1
        if self.count > 30000 or len(attrs) > 128:
            raise ValueError("html structure")
        if tag in ("script", "style", "noscript", "svg", "template"):
            self.skip += 1
        if self.skip:
            return
        a = {name: v or "" for name, v in attrs}
        if tag == "link" and "canonical" in a.get("rel", "").lower().split():
            self.canonical_present = True
            self.canonical_match |= a.get("href") in (URLS["release"], URLS["release"][len(ORIGIN):])
        key = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
        if tag == "meta" and key in ("author", "article:author"):
            self.author_tag = True
        if tag == "time" or (tag == "meta" and key in {
                "article:published_time", "article:modified_time", "date", "datepublished",
                "datemodified", "dc.date", "dc.date.issued", "dcterms.issued", "last-modified",
                "publication_date", "publishdate", "published_time", "modified_time"}):
            value = a.get("datetime" if tag == "time" else "content", "")
            if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9:.+-]{4,24}Z?)?", value):
                try:
                    datetime.fromisoformat(value)
                except ValueError:
                    return
                self.attributes.setdefault("time.datetime" if tag == "time" else key, set()).add(value)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg", "template") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def release(data, media):
    if media != "text/html":
        raise ValueError("media")
    p = Release()
    p.feed(data.decode("utf-8-sig"))
    p.close()
    visible = " ".join(" ".join(p.parts).lower().split())
    phrases = {
        "institution": r"\beuropean central bank\b", "release_label": r"\bpress release\b",
        "printed_date": r"\b19 december 2025\b", "date_with_clock": r"19 december 2025[, ]+(?:at )?\d\d?:\d\d",
        "regular": r"\b(?:regular(?:ly)?|periodic(?:ally)?|annual(?:ly)?)\b",
        "voluntary": r"\bvoluntar(?:y|ily)\b", "counterparties": r"\bcounterpart(?:ies|y)\b",
        "access": r"\baccess\b", "testing": r"\b(?:test|check|exercise|trial)(?:s|ing|ed)?\b",
        "refinancing": r"\b(?:standard|main|regular|longer-term) refinancing operations?\b",
        "standard_refinancing": r"\bstandard refinancing operations?\b",
        "year_2026": r"\b2026\b", "start_2026": r"\b(?:from|starting|as of|beginning|start in|starting in|begin in|commencing in|start of|introduced in) (?:[a-z]+ )?2026\b",
        "attribution_notice": r"reproduction (?:is )?(?:permitted|allowed|authori[sz]ed).{0,95}source.{0,30}(?:acknowledged|cited|stated|mentioned|indicated)",
    }
    # Keep only presence indicators and permitted timestamps, never surrounding text.
    evidence = {k: bool(re.search(v, visible)) for k, v in phrases.items()}
    paragraphs = [visible[max(0, m.start()-400):m.end()+400]
                  for m in re.finditer(r"\brefinancing operations?\b", visible)]
    near = {k: any(re.search(phrases[k], chunk) for chunk in paragraphs)
            for k in ("regular", "voluntary", "counterparties", "access", "testing",
                      "standard_refinancing", "start_2026")}
    if evidence["attribution_notice"] and evidence["printed_date"]:
        # For local semantic review only. No raw HTML, contacts or prose in receipts.
        for part in dict.fromkeys(" ".join(t.split()) for t in p.parts):
            if (re.search(r"refinancing|voluntar|reproduction|19 December 2025", part, re.I)
                    and not re.search(r"@|http|\+\d|contact|media enqu|\d{6}", part, re.I)):
                print(ascii(part[:420]))
    return dict(url_id=URLS["release"].split("/")[-1].removesuffix(".en.html"),
                canonical_present=p.canonical_present, canonical_matches=p.canonical_match,
                author_meta_present=p.author_tag, evidence=evidence, near_refinancing=near,
                iso_date_attributes={k: sorted(v)[:10] for k, v in p.attributes.items()})


def project(key, data, media):
    return {"rss": rss, "release": release}[key](data, media)


if __name__ == "__main__":
    key = sys.argv[1]
    if key not in ("rss", "release"):
        raise SystemExit(2)
    receive(key, project)
