"""Bound the outer zstd stream and inspect Parquet metadata before row decoding."""
from dataclasses import dataclass
import struct
import pyarrow as pa
import pyarrow.parquet as pq

MAX_EXPANSION = 1 << 30
MAX_FOOTER = 8 << 20
ZSTD = bytes.fromhex("28b52ffd")


class FormatLimit(ValueError):
    pass


def expansion_budget(parts, limit=MAX_EXPANSION):
    total = 0
    for part in parts:
        if part < 0 or part > limit - total:
            raise FormatLimit("decompression limit")
        total += part
    return total


def unwrap(source, destination, limit=MAX_EXPANSION):
    """Streams are seekable temporary files. Account outer + inner data cumulatively."""
    magic = source.read(4)
    source.seek(0)
    if magic == b"PAR1":
        return source, 0
    if magic != ZSTD:
        raise FormatLimit("unsupported container")
    total = 0
    with pa.CompressedInputStream(source, "zstd") as stream:
        while chunk := stream.read(min(65536, limit - total + 1)):
            total = expansion_budget((total, len(chunk)), limit)
            destination.write(chunk)
    destination.seek(0)
    return destination, total


@dataclass(frozen=True)
class Footer:
    row_groups: int
    columns: int
    rows: int
    declared_inner_bytes: int


def inspect_footer(stream, outer_bytes=0, limit=MAX_EXPANSION):
    stream.seek(0, 2)
    length = stream.tell()
    if length < 12:
        raise FormatLimit("short file")
    stream.seek(0)
    start = stream.read(4)
    stream.seek(-8, 2)
    footer_size, end = struct.unpack("<I4s", stream.read(8))
    if (start != b"PAR1" or end != b"PAR1" or not 0 < footer_size <=
            min(length - 12, MAX_FOOTER)):
        raise FormatLimit("unsupported footer")
    stream.seek(0)
    f = pq.ParquetFile(stream, thrift_string_size_limit=MAX_FOOTER,
                       thrift_container_size_limit=100000, pre_buffer=False)
    m = f.metadata
    if not (0 < m.num_columns <= 128 and 0 <= m.num_row_groups <= 10000):
        raise FormatLimit("metadata shape")
    inner = expansion_budget((m.row_group(i).column(j).total_uncompressed_size
                              for i in range(m.num_row_groups) for j in range(m.num_columns)),
                             limit - outer_bytes)
    return Footer(m.num_row_groups, m.num_columns, m.num_rows, inner)
