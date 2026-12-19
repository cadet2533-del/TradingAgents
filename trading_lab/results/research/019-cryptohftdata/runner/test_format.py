"""Container unit tests with zero market observations."""
import io
import unittest
import pyarrow as pa
import pyarrow.parquet as pq
from format_checks import FormatLimit, expansion_budget, inspect_footer, unwrap


def empty_container():
    out = io.BytesIO()
    with pq.ParquetWriter(out, pa.schema([("test_only", pa.int32())])):
        pass
    return out.getvalue()


class ContainerTests(unittest.TestCase):
    def test_pinned_codec(self):
        self.assertEqual(pa.__version__, "26.0.1")
        self.assertTrue(pa.Codec.is_available("zstd"))

    def test_raw_empty_footer(self):
        source, n = unwrap(io.BytesIO(empty_container()), io.BytesIO())
        self.assertEqual(n, 0)
        footer = inspect_footer(source)
        self.assertEqual((footer.columns, footer.rows, footer.row_groups), (1, 0, 0))

    def test_wrapped_empty_footer(self):
        raw = empty_container()
        frame = pa.compress(raw, codec="zstd").to_pybytes()
        source, n = unwrap(io.BytesIO(frame), io.BytesIO(), limit=len(raw))
        self.assertEqual(n, len(raw))
        self.assertEqual(inspect_footer(source, n).rows, 0)
        with self.assertRaises(FormatLimit):
            unwrap(io.BytesIO(frame), io.BytesIO(), limit=len(raw) - 1)

    def test_invalid_footer(self):
        for body in (b"", b"PAR1" + b"\xff" * 4 + b"PAR1", b"PAR1" + b"12345678"):
            with self.assertRaises(FormatLimit):
                inspect_footer(io.BytesIO(body))

    def test_cumulative_expansion(self):
        self.assertEqual(expansion_budget((1, 2), 3), 3)
        for values in ((1, 3), (-1,), (4,)):
            with self.assertRaises(FormatLimit):
                expansion_budget(values, 3)
