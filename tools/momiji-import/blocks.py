#!/usr/bin/env python3
"""Shared helpers: read blobs from a git dir and split a file change into -U0 change blocks."""
import subprocess, difflib, functools

class Repo:
    def __init__(self, gitdir): self.g = gitdir
    def git(self, *a, input=None, env=None, check=True):
        r = subprocess.run(['git', '--git-dir', self.g, *a], input=input, capture_output=True, env=env)
        if check and r.returncode:
            raise RuntimeError(f"git {' '.join(a)}: {r.stderr.decode(errors='replace')}")
        return r.stdout
    @functools.lru_cache(maxsize=None)
    def ls(self, ref):
        """path -> (mode, blob) for every file in ref's tree."""
        out = self.git('ls-tree', '-r', '-z', '--full-tree', ref)
        m = {}
        for ent in out.split(b'\0'):
            if not ent: continue
            meta, path = ent.split(b'\t', 1)
            mode, typ, sha = meta.split()
            m[path.decode()] = (mode.decode(), sha.decode())
        return m
    def blob(self, sha): return self.git('cat-file', 'blob', sha)
    def changed(self, a, b):
        out = self.git('diff', '--no-renames', '--name-status', '-z', a, b)
        parts = out.split(b'\0'); res = []
        for i in range(0, len(parts) - 1, 2):
            res.append((parts[i].decode(), parts[i + 1].decode()))
        return res

def is_binary(data): return b'\0' in data[:8000]

def blocks(old, new):
    """Return list of (i1, i2, newlines) on old's line list: replace old[i1:i2] by newlines."""
    a = old.splitlines(keepends=True); b = new.splitlines(keepends=True)
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != 'equal': out.append((i1, i2, b[j1:j2]))
    return a, out

def splice(a, chosen):
    """Apply a subset of blocks (sorted, disjoint) to old line list a."""
    res = []; pos = 0
    for i1, i2, nl in sorted(chosen, key=lambda x: (x[0], x[1])):
        res.extend(a[pos:i1]); res.extend(nl); pos = i2
    res.extend(a[pos:])
    return b''.join(res)
