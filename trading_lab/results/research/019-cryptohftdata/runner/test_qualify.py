import unittest
from qualify import DOCS, FixedOrigin, Visible, size_ok


class TransportTests(unittest.TestCase):
    def test_exact_size_limit(self):
        for size in ("1", "99999999", "100000000"):
            self.assertTrue(size_ok(200, [size], "identity"))

    def test_stop_before_get(self):
        for args in [(200, [], "identity"), (200, ["2", "2"], "identity"),
                     (200, ["100000001"], "identity"), (200, ["0"], "identity"),
                     (206, ["1"], "identity"), (302, ["1"], "identity"),
                     (200, ["1"], "gzip"), (200, ["-1"], "identity")]:
            self.assertFalse(size_ok(*args))

    def test_document_only(self):
        self.assertEqual(len(DOCS), 4)
        self.assertTrue(all("/download" not in url and "?" not in url for url in DOCS.values()))
        self.assertIsNone(FixedOrigin().redirect_request())

    def test_visible_legal_text(self):
        parser = Visible()
        parser.feed("<article><p>Internal use</p><script>hidden</script></article>")
        self.assertEqual("".join(parser.parts).strip(), "Internal use")
