"""Only metadata parser and documentation boundaries. Never open a connection."""
import unittest
from urllib.parse import urlsplit
from documents import extract, KEY, PAGES, DenyRedirect, MATCH


class DocumentTest(unittest.TestCase):
    def test_routes(self):
        self.assertEqual(MATCH.keys(), PAGES.keys())
        self.assertEqual(len(set(PAGES.values())), 9)
        for url in PAGES.values():
            parts = urlsplit(url)
            self.assertEqual(parts.scheme, "https")
            self.assertIn(parts.netloc, ("www.cryptohftdata.com", "developers.binance.com", "www.binance.com"))
            self.assertFalse(parts.query or parts.fragment or "download" in parts.path)
        self.assertIsNone(DenyRedirect().redirect_request())

    def test_visible_vs_embedded(self):
        result = extract("wire", "<script>" + KEY + "</script><p>REST snapshot</p>"
                         "<pre>depth example</pre><div>diff depth <code>first_update_id</code></div>")
        self.assertTrue(result["key_in_html"])
        self.assertFalse(result["key_in_prose"])
        self.assertEqual(result["referenced_fields"], ["first_update_id"])
        self.assertEqual([x[1] for x in result["matches"]], ["REST snapshot", "diff depth first_update_id"])

    def test_links_are_text_only(self):
        result = extract("terms", '<a href="/terms">Terms</a><p>Contact legal@example.org for rights</p>'
                         '<a href="/terms?user=1">Link</a>')
        self.assertEqual(result["matches"], [])
        self.assertEqual(result["legal_links"], ["/terms"])


if __name__ == "__main__":
    unittest.main()
