#!/usr/bin/env python3
"""Write a zip of one folder that is the same bytes every time: sorted entries, one fixed timestamp, Unix modes kept
(0755 for executables, 0644 otherwise), symlinks stored as symlinks.
usage: detzip.py <parent-dir> <folder-name> <out.zip> <unix-epoch>"""
import os, stat, sys, time, zipfile

parent, top, out, epoch = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
stamp = time.gmtime(max(epoch, 315532800))[:6]  # zip cannot store dates before 1980

def entry(rel, mode, compress=zipfile.ZIP_STORED):
    zi = zipfile.ZipInfo(rel, stamp)
    zi.create_system = 3
    zi.external_attr = (mode & 0xFFFF) << 16
    zi.compress_type = compress  # a ZipInfo does not inherit the archive's compression
    return zi

paths = []
for root, dirs, files in os.walk(os.path.join(parent, top)):
    dirs.sort()
    for name in sorted(dirs + files):
        paths.append(os.path.join(root, name))
paths.sort(key=lambda p: os.path.relpath(p, parent))
tmp = out + '.part'
with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    z.writestr(entry(top + '/', stat.S_IFDIR | 0o755), b'')
    for p in paths:
        rel = os.path.relpath(p, parent)
        st = os.lstat(p)
        if stat.S_ISLNK(st.st_mode):
            z.writestr(entry(rel, stat.S_IFLNK | 0o755), os.readlink(p))
        elif stat.S_ISDIR(st.st_mode):
            z.writestr(entry(rel + '/', stat.S_IFDIR | 0o755), b'')
        else:
            mode = stat.S_IFREG | (0o755 if st.st_mode & 0o111 else 0o644)
            with open(p, 'rb') as f:
                z.writestr(entry(rel, mode, zipfile.ZIP_DEFLATED), f.read())
os.replace(tmp, out)
