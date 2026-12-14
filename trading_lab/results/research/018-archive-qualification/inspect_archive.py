"""Local, read-only qualification of Zenodo 10600374. No network or extraction."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import stat
import zipfile

EXPECTED_MD5 = 'f1c7535f1287e4baccd2e8d2761610b1'
MAX_ZIP = 60_000_000
MAX_EXPANDED = 1_000_000_000
MAX_ENTRIES = 1000
CHUNK = 65536


def inspect(path, expected_md5=EXPECTED_MD5):
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        raise ValueError('not a regular input file')
    with path.open('rb') as raw:
        size = raw.seek(0, 2)
        if not 0 < size <= MAX_ZIP:
            raise ValueError('archive size limit')
        raw.seek(0)
        md5, sha = hashlib.md5(), hashlib.sha256()
        for chunk in iter(lambda: raw.read(CHUNK), b''):
            md5.update(chunk)
            sha.update(chunk)
        if md5.hexdigest() != expected_md5:
            raise ValueError('publisher MD5 mismatch')
        raw.seek(0)
        with zipfile.ZipFile(raw) as z:
            entries = z.infolist()
            if not 0 < len(entries) <= MAX_ENTRIES:
                raise ValueError('entry count limit')
            if sum(i.file_size for i in entries) > MAX_EXPANDED:
                raise ValueError('declared expansion limit')
            seen, files, total = set(), [], 0
            for i in entries:
                name = i.orig_filename
                p = PurePosixPath(name)
                kind = stat.S_IFMT(i.external_attr >> 16)
                if (not name or '\\' in name or '\x00' in name or ':' in name or
                    p.is_absolute() or '..' in p.parts or not p.parts or
                    str(p).casefold() in seen or kind not in (0, stat.S_IFREG, stat.S_IFDIR) or
                    i.flag_bits & 1):
                    raise ValueError('unsafe or duplicate entry')
                seen.add(str(p).casefold())
                if i.is_dir():
                    if i.file_size != 0:
                        raise ValueError('nonempty directory entry')
                    continue
                count, digest = 0, hashlib.sha256()
                with z.open(i) as entry:
                    for chunk in iter(lambda: entry.read(CHUNK), b''):
                        count += len(chunk)
                        total += len(chunk)
                        if total > MAX_EXPANDED or count > i.file_size:
                            raise ValueError('actual expansion limit')
                        digest.update(chunk)
                if count != i.file_size:
                    raise ValueError('entry size mismatch')
                files.append({'path': name, 'bytes': count, 'sha256': digest.hexdigest()})
            if not files:
                raise ValueError('no files')
    return {'archive_bytes': size, 'md5': md5.hexdigest(), 'sha256': sha.hexdigest(),
            'entries': len(entries), 'expanded_bytes': total, 'files': files,
            'scope': 'byte integrity and ZIP structure only; not market-data quality'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive')
    args = parser.parse_args()
    print(json.dumps(inspect(args.archive), indent=2, ensure_ascii=True))


if __name__ == '__main__':
    main()
