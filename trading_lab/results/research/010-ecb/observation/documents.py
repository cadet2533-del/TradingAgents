"""Inspect robots rules and the relevant ECB legal and RSS guidance in memory."""
import re
import sys
from html.parser import HTMLParser
from urllib.robotparser import RobotFileParser
from receive import AGENT, URLS, receive


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.parts = []
        self.press_link = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg", "template"):
            self.skip += 1
        if not self.skip and tag == "a" and dict(attrs).get("href") in (
                URLS["rss"], "/rss/press.html"):
            self.press_link = True
        if tag in ("p", "h1", "h2", "li", "br", "div", "dt", "dd"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg", "template") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data.replace("\n", " "))


def inspect(key, data, media):
    text = data.decode("utf-8-sig")
    if key == "robots":
        if media != "text/plain" or not re.search(r"(?im)^user-agent\s*:", text):
            raise ValueError()
        rules = RobotFileParser()
        rules.parse(text.splitlines())
        # Manual check of directives too, including wildcards unknown to robotparser.
        directives = [s.split("#")[0].strip() for s in text.splitlines()
                      if re.match(r"(?i)^\s*(user-agent|allow|disallow|crawl-delay|request-rate)\s*:", s)]
        for s in directives:
            if "@" not in s and "?" not in s:
                print(ascii(s[:180]))
        return dict(directive_count=len(directives),
                    can_fetch={k: rules.can_fetch(AGENT, u) for k, u in URLS.items() if k != key},
                    crawl_delay=rules.crawl_delay(AGENT))
    if media != "text/html":
        raise ValueError()
    parser = Text()
    parser.feed(text)
    parser.close()
    pattern = (r"copyright|reproduc|use of|information|author|permission|commercial|material|"
               r"restrict|automat|robot|crawl|licen[cs]|scrap|machine|attribut|right[s]? reserved|"
               r"re-use|using|RSS|poll|syndicat|press release|subscribe|aggregator|feed")
    phrases = [" ".join(s.split()) for s in "".join(parser.parts).splitlines()]
    matches = [s for s in phrases if re.search(pattern, s, re.I) and "@" not in s]
    for s in matches:
        print(ascii(s[:1100]))
    return dict(relevant_fragments=len(matches), press_feed_link=parser.press_link)


if __name__ == "__main__":
    obj = sys.argv[1]
    if obj not in ("robots", "terms", "guide"):
        raise SystemExit(2)
    receive(obj, inspect)
