"""Shared helpers for tools/series.py and tools/prove-series.py. Python standard library and git only."""
import os, re, subprocess, tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATCHES = os.path.join(REPO, 'patches')

# Header fields every patch in the series must carry. Each tuple lists accepted spellings of one field
# (the hardening patches use the longer forms).
FIELDS = [
    ('What',),
    ('Why', 'Why an old macOS needs it'),
    ('OS-Range', 'OS versions'),
    ('Origin',),
    ('Security', 'Security-relevant'),
    ('Test', 'How to tell it works'),
]
EXCLUDED_FIELDS = [('Excluded',), ('Origin',)]


def read_series(path):
    """Entries of a series file, in order (blank lines and # comments skipped)."""
    out = []
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if line and not line.startswith('#'):
            out.append(line)
    return out


def split_patch(text):
    """(header, diff) of a patch file: the header is everything before the first 'diff --git' line,
    without a format-patch diffstat."""
    m = re.search(r'(?m)^diff --git ', text)
    if not m:
        return text, ''
    head = text[:m.start()]
    sep = re.search(r'(?m)^---\n', head)
    if sep:
        head = head[:sep.start()]
    return head, text[m.start():]


def header_info(text):
    """Subject, author, date and message body from a patch header (mbox or plain 'Subject:' form)."""
    head, _ = split_patch(text)
    lines = head.split('\n')
    subject, author, date, body, i = '', None, None, [], 0
    if lines and lines[0].startswith('From ') and len(lines[0].split()) > 1 and re.match(r'[0-9a-f]{40}', lines[0].split()[1]):
        i = 1
    while i < len(lines):
        l = lines[i]
        if l.startswith('From: '):
            author = l[6:].strip()
        elif l.startswith('Date: '):
            date = l[6:].strip()
        elif l.startswith('Subject: '):
            subject = l[9:].strip()
            while i + 1 < len(lines) and lines[i + 1].startswith(' '):
                i += 1; subject += ' ' + lines[i].strip()
        elif l.strip() == '':
            body = lines[i + 1:]
            break
        else:
            body = lines[i:]
            break
        i += 1
    subject = re.sub(r'^\[PATCH[^\]]*\]\s*', '', subject)
    subject = re.sub(r'^\[hardening\]\s*', '', subject)
    return dict(subject=subject, author=author, date=date, body='\n'.join(body).strip() + '\n')


def missing_fields(text, fields=FIELDS):
    info = header_info(text)
    body = info['body']
    miss = []
    for names in fields:
        if not any(re.search(r'(?m)^' + re.escape(n) + r':', body) for n in names):
            miss.append(names[0])
    return miss


def touched_paths(text):
    """Paths a patch reads or writes (a/ and b/ sides of each diff --git)."""
    paths = []
    for m in re.finditer(r'(?m)^diff --git a/(\S+) b/(\S+)$', text):
        for p in (m.group(1), m.group(2)):
            if p not in paths:
                paths.append(p)
    return paths


def per_file(diff):
    """Split a diff into (path, file_diff) chunks."""
    parts = re.split(r'(?m)^(?=diff --git )', diff)
    out = []
    for p in parts:
        m = re.match(r'diff --git a/(\S+) b/(\S+)', p)
        if m:
            out.append((m.group(2), p))
    return out


class Git:
    """A git directory (bare is fine, blobless partial clone is fine) with a private index."""

    def __init__(self, gitdir):
        self.dir = gitdir
        fd, self.index = tempfile.mkstemp(prefix='omb-index-')
        os.close(fd); os.unlink(self.index)
        self.env = dict(os.environ, GIT_INDEX_FILE=self.index)

    def run(self, *args, input=None, check=True, env=None):
        r = subprocess.run(['git', '--git-dir', self.dir, *args], input=input, capture_output=True,
                           env=env or self.env)
        if check and r.returncode:
            raise RuntimeError(f"git {' '.join(args)}: {r.stderr.decode(errors='replace').strip()}")
        return r

    def out(self, *args, **kw):
        return self.run(*args, **kw).stdout.decode().strip()

    def read_tree(self, ref):
        self.run('read-tree', ref)

    def apply_cached(self, patch_bytes, three_way=False):
        args = ['apply', '--cached', '--binary', '--whitespace=nowarn']
        if three_way:
            args.append('--3way')
        r = self.run(*args, '-', input=patch_bytes, check=False)
        return r.returncode == 0, r.stderr.decode(errors='replace').strip()

    def write_tree(self):
        return self.out('write-tree', '--missing-ok')

    def commit(self, tree, parent, message, author=None, date=None):
        env = dict(self.env)
        name, email = 'omb patch series', 'noreply@omb.invalid'
        if author:
            m = re.match(r'(.*?)\s*<([^>]*)>', author)
            if m:
                name, email = m.group(1) or name, m.group(2)
        env.update(GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=email, GIT_COMMITTER_NAME=name, GIT_COMMITTER_EMAIL=email)
        if date:
            env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
        return self.run('commit-tree', tree, '-p', parent, input=message.encode(), env=env).stdout.decode().strip()

    def close(self):
        if os.path.exists(self.index):
            os.unlink(self.index)


def series_entries(patches_dir=PATCHES):
    return read_series(os.path.join(patches_dir, 'series'))


def excluded_entries(patches_dir=PATCHES):
    p = os.path.join(patches_dir, 'excluded', 'series')
    return ['excluded/' + e for e in read_series(p)] if os.path.exists(p) else []


def manifest(patches_dir=PATCHES):
    """(mode, blob, path) for each whole file in excluded/MANIFEST."""
    out = []
    p = os.path.join(patches_dir, 'excluded', 'MANIFEST')
    if os.path.exists(p):
        for line in open(p, encoding='utf-8'):
            if line.strip() and not line.startswith('#'):
                mode, blob, _size, _group, path = line.rstrip('\n').split(None, 4)
                out.append((mode, blob, path))
    return out
