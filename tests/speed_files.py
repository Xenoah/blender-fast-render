# SPDX-License-Identifier: GPL-3.0-or-later
"""Deduplicate identical file tails. Verify original bytes and optionally restore.
Use inside the evidence folder with 'python3 speed_files.py --restore'.
"""
import argparse
from base64 import b64encode, b64decode
import hashlib
import json
from pathlib import Path
import zipfile


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write(root, path):
    entries, bases = {}, {}
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(root.rglob('*')):
            if not f.is_file() or f.name in ('report.html','duplicates.json','speed_files.py'):
                continue
            name=f.relative_to(root).as_posix()
            data=f.read_bytes()
            entry=entries[name]=dict(sha256=digest(data),size=len(data))
            if f.suffix in ('.blend','.exr','.png') and len(data)>65536:
                key=digest(data[-65536:])
                if key in bases:
                    base=bases[key]
                    original=(root/base).read_bytes()
                    common=min(len(data),len(original))-32768
                    if common>0 and original[-common:]==data[-common:]:
                        entry.update(source=base,tail=common,
                                     prefix=b64encode(data[:-common]).decode('ascii'))
                        continue
                else:
                    bases[key]=name
            z.writestr(name,data)
        z.writestr('duplicates.json',json.dumps(entries,indent=2))
        z.write(__file__,'speed_files.py')


def verify(root,restore):
    def target(name):
        f=(root/name).resolve()
        if not f.is_relative_to(root) or f.suffix not in ('.exr','.png','.blend'):
            raise ValueError(name)
        return f

    n=0
    entries=json.loads((root/'duplicates.json').read_text(encoding='utf8'))
    for name, row in entries.items():
        if 'source' in row:
            source=target(row['source'])
            data=b64decode(row['prefix'],validate=True)+source.read_bytes()[-row['tail']:]
            path=target(name)
            if path.exists() and path.read_bytes()!=data:
                raise ValueError(name)
            n+=1
        else:
            path=(root/name).resolve()
            if not path.is_relative_to(root):
                raise ValueError(name)
            data=path.read_bytes()
        if digest(data)!=row['sha256'] or len(data)!=row['size']:
            raise ValueError(name)
        if restore and not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('xb') as f:
                f.write(data)
    print(len(entries),'original files verified by SHA-256,',n,'deduplicated')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--root',type=Path,default=Path.cwd())
    ap.add_argument('--write',type=Path)
    ap.add_argument('--restore',action='store_true')
    opts=ap.parse_args()
    if opts.write:
        write(opts.root.resolve(),opts.write)
    else:
        verify(opts.root.resolve(),opts.restore)
