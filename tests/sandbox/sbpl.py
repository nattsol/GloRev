#!/usr/bin/env python3
"""Static checker for Firefox's macOS Seatbelt (SBPL) policies on old macOS.

Reads the policy literals out of a Firefox source tree (security/sandbox/mac/SandboxPolicy*.h), assembles each
process type's profile the way security/sandbox/mac/Sandbox.mm does, and evaluates it with a small SBPL interpreter
for a given macOS version and parameter set. Seatbelt evaluates a profile as a Scheme program when a process starts
its sandbox; a name the running system does not define (an operation, a filter or a constant) makes
sandbox_init_with_parameters fail, and Firefox then crashes the child on purpose. So the question per process and OS
version is: which sandbox names does this profile evaluate there, and is each one known to exist on that version?

"Known to exist" comes from a reference tree: a Firefox release that shipped sandboxed on that version (for example
ESR 78 for 10.9 to 10.11 and ESR 115 for 10.12 to 10.14). Every name its profiles evaluate at that version is taken as
proven present there. A name guarded by (defined? 'name) is followed down both branches: the checker requires that
every unproven name used inside the guarded branch is itself guarded.

Subcommands:
  check   SRC [--ref REF ...] [--names V.json] --os 1010  report names a policy uses that the version may lack
  rules   SRC --os 1500 --type content                print the rules a profile produces (normalised)
  same    SRC_A SRC_B --os 1500 [--os ...]             exit 0 when two trees produce identical rules
  emit    SRC --os 1010 --out DIR                      write each assembled profile and its parameters for
                                                       an on-target compile test with sandbox-exec
Exit status: 0 clean, 1 findings, 2 usage or parse error.
"""

import argparse
import itertools
import json
import os
import re
import sys

# --------------------------------------------------------------------------- reading the policy literals

LITERAL_RE = re.compile(r'static const char (\w+)\[\]\s*=\s*R"SANDBOX_LITERAL\((.*?)\)SANDBOX_LITERAL";', re.S)


PUSH_RE = re.compile(r'params\.push_back\("([A-Z0-9_]+)"\)')
TYPE_RE = re.compile(r"aInfo\.type == MacSandboxType_(\w+)")
KIND_OF_TYPE = {"Utility": "utility", "RDD": "rdd", "Socket": "socket", "GMP": "gmp", "Content": "content",
                "GPU": "gpu"}


def read_passed_params(src):
    """Which parameters StartMacSandbox() in Sandbox.mm passes to each process type's policy. None when the tree has
    no Sandbox.mm (then every parameter is passed)."""
    path = os.path.join(src, "security", "sandbox", "mac", "Sandbox.mm")
    if not os.path.exists(path):
        return None
    text = open(path, encoding="utf-8").read()
    start = text.find("bool StartMacSandbox(")
    body = text[start:text.find("sandbox_init_with_parameters(profile", start)]
    common = set(PUSH_RE.findall(body[:body.find("aInfo.type == MacSandboxType_")]))
    marks = [(m.start(), m.group(1)) for m in TYPE_RE.finditer(body)]
    out = {}
    for i, (pos, typ) in enumerate(marks):
        seg = body[pos:marks[i + 1][0] if i + 1 < len(marks) else len(body)]
        kind = KIND_OF_TYPE.get(typ)
        if not kind:
            continue
        if kind == "utility":
            am = seg.find("UTILITY_AUDIO_DECODING_APPLE_MEDIA")
            am_seg = seg[am:seg.find("break;", am)] if am >= 0 else ""
            rest = seg.replace(am_seg, "")
            out["utility"] = common | set(PUSH_RE.findall(rest))
            out["utility+applemedia"] = out["utility"] | set(PUSH_RE.findall(am_seg))
        else:
            out[kind] = common | set(PUSH_RE.findall(seg))
    return out


def read_literals(src):
    d = os.path.join(src, "security", "sandbox", "mac")
    if not os.path.isdir(d):
        d = src  # a flat folder of SandboxPolicy*.h files
    out = {}
    for name in sorted(os.listdir(d)):
        if name.startswith("SandboxPolicy") and name.endswith(".h"):
            with open(os.path.join(d, name), encoding="utf-8") as f:
                text = f.read()
            for m in LITERAL_RE.finditer(text):
                out[m.group(1)] = m.group(2)
    return out


# Which literals make up each process type's profile, mirroring StartMacSandbox() in Sandbox.mm.
# Each entry: (profile name, [literal names], extra condition names that select an addend).
PROFILES = {
    "content": ["SandboxPolicyContent"],
    "content+audio": ["SandboxPolicyContent", "SandboxPolicyContentAudioAddend"],
    "content+file": ["SandboxPolicyContent", "SandboxPolicyContentFileAddend"],
    "gmp": ["SandboxPolicyGMP"],
    "rdd": ["SandboxPolicyRDD"],
    "socket": ["SandboxPolicySocket"],
    "utility": ["SandboxPolicyUtility"],
    "utility+applemedia": ["SandboxPolicyUtility", "SandboxPolicyUtilityMediaServiceAppleMediaAddend"],
    "gpu": ["SandboxPolicyGPU"],
}

# Older trees named some literals differently.
ALIASES = {
    "SandboxPolicyUtilityMediaServiceAppleMediaAddend": ["SandboxPolicyUtilityAudioDecoderAppleMediaAddend"],
    "SandboxPolicyRDD": [],
    "SandboxPolicyGPU": [],
}


def assemble(literals, kind):
    parts = []
    for name in PROFILES[kind]:
        text = literals.get(name)
        if text is None:
            for alt in ALIASES.get(name, []):
                text = literals.get(alt)
                if text is not None:
                    break
        if text is None:
            return None
        parts.append(text)
    return "\n".join(parts)


HOME = "/Users/tester"
APP = "/Applications/Browser.app"


def params_for(kind, osv, variant, passed=None):
    """Parameters as Sandbox.mm passes them. variant picks level and optional parameters. passed: the set of
    parameter names Sandbox.mm passes to this process type (from read_passed_params), or None for all."""
    p = {"IS_ROSETTA_TRANSLATED": "FALSE", "SHOULD_LOG": "FALSE", "MAC_OS_VERSION": str(osv), "APP_PATH": APP}
    base = kind.split("+")[0]
    if base == "content":
        level = variant.get("level", 3)
        p.update({
            "SANDBOX_LEVEL_1": "TRUE" if level == 1 else "FALSE",
            "SANDBOX_LEVEL_2": "TRUE" if level == 2 else "FALSE",
            "SANDBOX_LEVEL_3": "TRUE" if level == 3 else "FALSE",
            "PROFILE_DIR": HOME + "/Library/Application Support/Browser/Profiles/test",
            "HOME_PATH": HOME,
            "HAS_SANDBOXED_PROFILE": "TRUE" if variant.get("profile", True) else "FALSE",
            "HAS_WINDOW_SERVER": "TRUE" if variant.get("windowserver", False) else "FALSE",
            "DARWIN_USER_CACHE_DIR": "/private/var/folders/xx/yyyy/C",
        })
    elif base == "gmp":
        p.update({"PLUGIN_PATH": HOME + "/Library/Application Support/Browser/Profiles/test/gmp-widevinecdm/4.10",
                  "HAS_WINDOW_SERVER": "FALSE"})
        if variant.get("plugin_binary", True):
            p["PLUGIN_BINARY_PATH"] = p["PLUGIN_PATH"] + "/libwidevinecdm.dylib"
    elif base in ("rdd", "socket"):
        p["HOME_PATH"] = HOME
    elif base == "utility":
        p["APP_BINARY_PATH"] = APP + "/Contents/MacOS/plugin-container.app"
    elif base == "gpu":
        p.update({"HOME_PATH": HOME, "DARWIN_USER_CACHE_DIR": "/private/var/folders/xx/yyyy/C",
                  "BUNDLE_ID_CACHE_DIR": "/private/var/folders/xx/yyyy/C/org.mozilla.firefox.gpu",
                  "ALLOW_REMOTE_APPLE_IMAGEIO": "TRUE"})
    if variant.get("crash_port", False):
        p["CRASH_PORT"] = "gecko-crash-server-pipe.123"
    if variant.get("log", False):
        p["SHOULD_LOG"] = "TRUE"
    if passed is not None:
        names = passed.get(kind) or passed.get(kind.split("+")[0])
        if names is not None:
            p = {k: v for k, v in p.items() if k in names}
    return p


VARIANTS = {
    "content": [{"level": 3}, {"level": 3, "windowserver": True}, {"level": 2}, {"level": 1},
                {"level": 3, "log": True, "crash_port": True}],
    "gmp": [{}, {"plugin_binary": False}, {"log": True, "crash_port": True}],
}


def variants(kind):
    return VARIANTS.get(kind.split("+")[0], [{}, {"log": True, "crash_port": True}])


# --------------------------------------------------------------------------- SBPL reader

class Sym(str):
    pass


class Regex(str):
    pass


TOKEN_RE = re.compile(r'''\s+|;[^\n]*|(\#")|(")|(\()|(\))|(')|([^\s()";']+)''')


def tokenize(text):
    i, n = 0, len(text)
    while i < n:
        m = TOKEN_RE.match(text, i)
        if not m:
            raise SyntaxError("cannot read at %d: %r" % (i, text[i:i + 30]))
        i = m.end()
        if m.group(1) or m.group(2):
            raw = m.group(1) is not None
            buf = []
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n:
                    if raw:
                        buf.append(text[i:i + 2])
                    else:
                        c = text[i + 1]
                        buf.append({"n": "\n", "t": "\t"}.get(c, c))
                    i += 2
                    continue
                buf.append(text[i])
                i += 1
            if i >= n:
                raise SyntaxError("unterminated string")
            i += 1
            yield ("regex" if raw else "str", "".join(buf))
        elif m.group(3):
            yield ("(", None)
        elif m.group(4):
            yield (")", None)
        elif m.group(5):
            yield ("'", None)
        elif m.group(6):
            yield ("atom", m.group(6))


def parse(text):
    toks = list(tokenize(text))
    pos = [0]

    def form():
        kind, val = toks[pos[0]]
        pos[0] += 1
        if kind == "(":
            items = []
            while toks[pos[0]][0] != ")":
                items.append(form())
            pos[0] += 1
            return items
        if kind == ")":
            raise SyntaxError("unexpected )")
        if kind == "'":
            return [Sym("quote"), form()]
        if kind == "str":
            return val
        if kind == "regex":
            return Regex(val)
        a = val
        if re.fullmatch(r"-?\d+", a):
            return int(a)
        if re.fullmatch(r"#o[0-7]+", a):
            return int(a[2:], 8)
        if a == "#t":
            return True
        if a == "#f":
            return False
        return Sym(a)

    out = []
    while pos[0] < len(toks):
        out.append(form())
    return out


# --------------------------------------------------------------------------- SBPL evaluator

# Names the sandbox language defines, by kind. Anything a profile evaluates that is not defined by the profile itself
# and not one of the Scheme helpers below is treated as a sandbox name and must be known on the target version.
SCHEME_HELPERS = {"param", "string->number", "string=?", "string?", "string-append", "regex-quote", "=", "<", ">", "<=",
                  ">=", "not", "list", "number->string"}
SPECIAL = {"version", "define", "if", "when", "begin", "and", "or", "quote", "allow", "deny", "debug", "with-filter",
           "defined?", "let"}


class Maybe:
    """The truth value of (defined? 'name) for a name not proven on the target version.
    negated: the value of (not (defined? 'name))."""

    def __init__(self, names, negated=False):
        self.names = frozenset(names)
        self.negated = negated


class Op:
    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return self.name


class Filter:
    def __init__(self, name, args):
        self.name, self.args = name, tuple(args)

    def __repr__(self):
        def show(a):
            if isinstance(a, Regex):
                return '#"%s"' % a
            if isinstance(a, str) and not isinstance(a, Sym):
                return json.dumps(a)
            return repr(a)
        return "(%s%s)" % (self.name, "".join(" " + show(a) for a in self.args))


class Modifier(Filter):
    pass


class Closure:
    def __init__(self, params, body, env):
        self.params, self.body, self.env = params, body, env


class Env(dict):
    def __init__(self, parent=None):
        super().__init__()
        self.parent = parent

    def find(self, k):
        e = self
        while e is not None:
            if k in e:
                return e
            e = e.parent
        return None


class Evaluator:
    def __init__(self, params, proven, kinds, assume_present=False):
        """params: dict; proven: dict sandbox name -> list of frozensets of guard names under which it is known
        present (an empty frozenset: present unconditionally); None accepts every name.
        kinds: dict name -> 'op' | 'filter' | 'const' | 'modifier' (from the vocabulary)."""
        self.params, self.proven, self.kinds = params, proven, kinds
        self.assume_present = assume_present
        self.rules = []          # (action, ops, filters, context filters, assumptions)
        self.used = {}           # sandbox name -> set of assumption-sets it was used under
        self.violations = []     # (name, assumptions)
        self.assumed = frozenset()
        self.ctx = ()            # with-filter stack

    # names
    def lookup(self, name, env):
        e = env.find(name)
        if e is not None:
            return e[name]
        if name in SCHEME_HELPERS:
            return ("helper", name)
        kind = self.kinds.get(name)
        if kind is None:
            # A name nobody's vocabulary knows: record and treat as an operation.
            kind = "op"
        self.used.setdefault(name, set()).add(self.assumed)
        if not self.known(name):
            self.violations.append((name, self.assumed))
        if kind == "op":
            return Op(name)
        if kind == "const":
            return Sym(name)
        if kind == "modifier":
            return ("modifier", name)
        return ("filter", name)

    def known(self, name):
        if self.proven is None or name in self.assumed:
            return True
        conds = self.proven.get(name)
        return bool(conds) and any(c <= self.assumed for c in conds)

    def truthy(self, v):
        return v is not False and v is not None

    def ev(self, x, env):
        if isinstance(x, Sym):
            return self.lookup(str(x), env)
        if not isinstance(x, list):
            return x
        if not x:
            return None
        head = x[0]
        if isinstance(head, Sym) and str(head) in SPECIAL and env.find(str(head)) is None:
            return getattr(self, "sf_" + str(head).replace("-", "_").replace("?", "_p"))(x, env)
        f = self.ev(head, env)
        args = [self.ev(a, env) for a in x[1:]]
        return self.apply(f, args)

    def apply(self, f, args):
        if isinstance(f, Closure):
            env = Env(f.env)
            for p, a in zip(f.params, args):
                env[p] = a
            r = None
            for b in f.body:
                r = self.ev(b, env)
            return r
        if isinstance(f, tuple) and f[0] == "helper":
            return self.helper(f[1], args)
        if isinstance(f, tuple) and f[0] == "filter":
            return Filter(f[1], args)
        if isinstance(f, tuple) and f[0] == "modifier":
            return Modifier(f[1], args)
        if isinstance(f, Op):
            # e.g. (regex ...) aliased to an op name by mistake; record as a filter call
            return Filter(f.name, args)
        raise TypeError("cannot apply %r" % (f,))

    def helper(self, name, a):
        if name == "param":
            return self.params.get(a[0], False)
        if name == "string->number":
            if a[0] is False:
                raise ValueError("string->number of a missing parameter")
            return int(a[0])
        if name == "number->string":
            return str(a[0])
        if name == "string=?":
            if not isinstance(a[0], str) or not isinstance(a[1], str):
                raise ValueError("string=? on a non-string (%r, %r): a missing parameter" % (a[0], a[1]))
            return a[0] == a[1]
        if name == "string?":
            return isinstance(a[0], str) and not isinstance(a[0], Sym)
        if name == "string-append":
            if not all(isinstance(s, str) for s in a):
                raise ValueError("string-append on a non-string: a missing parameter")
            return "".join(a)
        if name == "regex-quote":
            return re.sub(r"([\\^$.|?*+()\[\]{}])", r"\\\1", a[0])
        if name == "not":
            if isinstance(a[0], Maybe):
                return Maybe(a[0].names, not a[0].negated)
            return not self.truthy(a[0])
        if name == "list":
            return list(a)
        cmp = {"=": lambda x, y: x == y, "<": lambda x, y: x < y, ">": lambda x, y: x > y,
               "<=": lambda x, y: x <= y, ">=": lambda x, y: x >= y}
        if name in cmp:
            return cmp[name](a[0], a[1])
        raise NameError(name)

    # special forms
    def sf_version(self, x, env):
        return None

    def sf_quote(self, x, env):
        return x[1]

    def sf_define(self, x, env):
        target = x[1]
        if isinstance(target, list):
            env[str(target[0])] = Closure([str(p) for p in target[1:]], x[2:], env)
        else:
            env[str(target)] = self.ev(x[2], env)
        return None

    def sf_let(self, x, env):
        e = Env(env)
        for name, val in x[1]:
            e[str(name)] = self.ev(val, env)
        r = None
        for b in x[2:]:
            r = self.ev(b, e)
        return r

    def branch(self, cond, then, other, env):
        if isinstance(cond, Maybe):
            # Follow both branches; the one taken when the names exist runs with them assumed present.
            present, absent = (other, then) if cond.negated else (then, other)
            saved = self.assumed
            self.assumed = saved | cond.names
            if present is not None:
                self.ev(present, env)
            self.assumed = saved
            if absent is not None:
                self.ev(absent, env)
            return None
        if self.truthy(cond):
            return self.ev(then, env) if then is not None else None
        return self.ev(other, env) if other is not None else None

    def sf_if(self, x, env):
        cond = self.ev(x[1], env)
        return self.branch(cond, x[2], x[3] if len(x) > 3 else None, env)

    def sf_when(self, x, env):
        cond = self.ev(x[1], env)
        return self.branch(cond, [Sym("begin")] + x[2:], None, env)

    def sf_begin(self, x, env):
        r = None
        for b in x[1:]:
            r = self.ev(b, env)
        return r

    def sf_and(self, x, env):
        names = set()
        for a in x[1:]:
            v = self.ev(a, env)
            if isinstance(v, Maybe):
                if v.negated:
                    raise ValueError("(and (not (defined? ...)) ...) is not supported by this checker")
                names |= v.names
                continue
            if not self.truthy(v):
                return False
        return Maybe(names) if names else True

    def sf_or(self, x, env):
        maybes = []
        for a in x[1:]:
            v = self.ev(a, env)
            if isinstance(v, Maybe):
                maybes.append(v)
                continue
            if self.truthy(v):
                return v
        return maybes[0] if maybes else False

    def sf_defined_p(self, x, env):
        q = x[1]
        name = str(q[1] if isinstance(q, list) else q)
        if env.find(name) is not None or name in SCHEME_HELPERS:
            return True
        if self.assume_present:
            return True
        if self.proven is None:
            return Maybe([name])
        conds = self.proven.get(name)
        if conds and frozenset() in conds:
            return True
        if name in self.assumed:
            return True
        return Maybe([name])

    def sf_debug(self, x, env):
        self.lookup(str(x[1]), env)
        self.rules.append(("debug", (str(x[1]),), (), self.ctx, self.assumed))
        return None

    def sf_with_filter(self, x, env):
        self.lookup("with-filter", env)
        f = self.ev(x[1], env)
        saved = self.ctx
        self.ctx = saved + (f,)
        for b in x[2:]:
            self.ev(b, env)
        self.ctx = saved
        return None

    def action(self, kind, x, env):
        ops, filters = [], []
        for a in x[1:]:
            v = self.ev(a, env)
            if isinstance(v, Op):
                ops.append(v.name)
            elif isinstance(v, Sym) and str(v) == "default":
                ops.append("default")
            elif isinstance(v, (Filter, Modifier)):
                filters.append(v)
            elif v is None:
                continue
            else:
                filters.append(Filter("?", [v]))
        self.rules.append((kind, tuple(ops), tuple(filters), self.ctx, self.assumed))
        return None

    def sf_allow(self, x, env):
        return self.action("allow", x, env)

    def sf_deny(self, x, env):
        return self.action("deny", x, env)


# Vocabulary: what kind of thing each sandbox name is. Built from every profile the checker has seen; a name absent here
# is treated as an operation (safe: it is still checked against the proven set).
VOCAB = {}
for n in """default file* file-read* file-read-data file-read-metadata file-read-xattr file-write* file-write-data
file-write-create file-write-unlink file-write-mode file-write-xattr file-ioctl file-map-executable file-issue-extension
process-info* process-info-pidinfo process-info-setcontrol process-info-codesignature process-exec process-fork
nvram* iokit-get-properties iokit-set-properties iokit-open mach-lookup mach-register sysctl-read sysctl-write
ipc-posix-shm ipc-posix-shm* ipc-posix-shm-read-data ipc-posix-shm-read* ipc-posix-shm-write-data
ipc-posix-shm-write-create ipc-posix-sem signal user-preference-read user-preference-write network-outbound
network-inbound network-bind network* system-socket device-microphone device-camera job-creation
appleevent-send distributed-notification-post""".split():
    VOCAB[n] = "op"
for n in """subpath literal regex require-all require-any require-not file-mode sysctl-name sysctl-name-regex
sysctl-name-prefix global-name global-name-regex local-name xpc-service-name xpc-service-name-regex
iokit-user-client-class iokit-connection iokit-property iokit-registry-entry-class preference-domain ipc-posix-name
ipc-posix-name-regex extension extension-class vnode-type target control-name remote local socket-domain
socket-protocol socket-type""".split():
    VOCAB[n] = "filter"
for n in "self tcp udp AF_SYSTEM AF_ROUTE AF_UNIX REGULAR-FILE SYMLINK DIRECTORY no-log".split():
    VOCAB[n] = "const"
VOCAB["with"] = "modifier"
# The language's own forms are names too; with-filter is a newer one.
VOCAB["with-filter"] = "form"


def evaluate(text, params, proven, assume_present=False):
    ev = Evaluator(params, proven, VOCAB, assume_present)
    env = Env()
    for form in parse(text):
        ev.ev(form, env)
    return ev


def atoms(rules):
    """Rules as Seatbelt reads them: an allow or deny with several operations and several filters stands for every
    (operation, filter) pair, and the order of allow rules between two deny rules does not matter. Returns a list of
    segments: each deny atom in order, and between them the set of allow atoms."""
    out, current = [], set()
    for kind, ops, filters, ctx, assumed in rules:
        mods = tuple(repr(f) for f in filters if isinstance(f, Modifier))
        flts = [repr(f) for f in filters if not isinstance(f, Modifier)] or [""]
        c = " ".join(map(repr, ctx))
        items = [(kind, op, f, c, mods) for op in (ops or ("",)) for f in flts]
        if kind == "allow":
            current.update(items)
        else:
            if current:
                out.append(("allow-set", frozenset(current)))
                current = set()
            for it in items:
                out.append(("rule", it))
    if current:
        out.append(("allow-set", frozenset(current)))
    return out


def norm_rule(r):
    kind, ops, filters, ctx, assumed = r
    return "%s %s %s%s" % (kind, " ".join(ops), " ".join(map(repr, filters)),
                           (" [with-filter %s]" % " ".join(map(repr, ctx))) if ctx else "")


# --------------------------------------------------------------------------- proven names from reference trees

def proven_from(ref_trees, osv, kinds=None):
    """Every sandbox name a shipped reference release evaluates at this OS version, over every variant, with the
    (defined? ...) guards it was under. A name used with no guard is proven present on that version; a name used only
    under guards is proven present wherever those guards hold."""
    table = {}
    sources = {}
    for ref in ref_trees:
        lits = read_literals(ref)
        for kind in PROFILES:
            if kinds and kind.split("+")[0] not in kinds:
                continue
            text = assemble(lits, kind)
            if text is None:
                continue
            for var in variants(kind):
                try:
                    ev = evaluate(text, params_for(kind, osv, var), {})
                except Exception:
                    continue
                for n, assumption_sets in ev.used.items():
                    for asm in assumption_sets:
                        lst = table.setdefault(n, [])
                        if asm not in lst:
                            lst.append(asm)
                    sources.setdefault(n, "%s:%s" % (os.path.basename(os.path.normpath(ref)), kind))
    return table, sources


# --------------------------------------------------------------------------- commands

def cmd_check(a):
    lits = read_literals(a.src)
    passed = read_passed_params(a.src)
    findings = 0
    report = {}
    for osv in a.os:
        refs = [r for r in a.ref]
        proven, _ = proven_from(refs, osv, a.ref_types) if refs else (None, {})
        if a.names:
            with open(a.names) as f:
                vocab = json.load(f)
            proven = proven if proven is not None else {}
            for name in vocab.get("operations", []) + vocab.get("prelude", []):
                proven.setdefault(name, []).append(frozenset())
        for name in a.extra or []:
            proven = proven if proven is not None else {}
            proven.setdefault(name, []).append(frozenset())
        for kind in PROFILES:
            if a.type and kind not in a.type:
                continue
            text = assemble(lits, kind)
            if text is None:
                continue
            bad = {}
            errors = []
            for var in variants(kind):
                try:
                    ev = evaluate(text, params_for(kind, osv, var, passed), proven)
                except Exception as e:  # a profile that cannot be evaluated is a finding too
                    errors.append("%s: %s" % (json.dumps(var), e))
                    continue
                for name, assumed in ev.violations:
                    bad.setdefault(name, set()).add(" & ".join(sorted(assumed)) or "unguarded")
            key = "%s@%s" % (kind, osv)
            report[key] = {"unproven": {k: sorted(v) for k, v in sorted(bad.items())}, "errors": errors}
            if bad or errors:
                findings += 1
    if a.json:
        print(json.dumps(report, indent=1))
    else:
        for key, r in report.items():
            status = "OK" if not r["unproven"] and not r["errors"] else "FINDINGS"
            print("%-28s %s" % (key, status))
            for n, where in r["unproven"].items():
                print("    unproven name %-28s used: %s" % (n, ", ".join(where)))
            for e in r["errors"]:
                print("    error " + e)
    return 1 if findings else 0


def rules_of(src, kind, osv, var, semantic=False):
    text = assemble(read_literals(src), kind)
    if text is None:
        return None
    ev = evaluate(text, params_for(kind, osv, var, read_passed_params(src)), None, assume_present=True)
    if semantic:
        return atoms(ev.rules)
    return [norm_rule(r) for r in ev.rules]


def cmd_proven(a):
    table, sources = proven_from(a.ref, a.os[0], a.ref_types)
    for n in sorted(table):
        conds = ["unconditional" if not c else "if " + " & ".join(sorted(c)) for c in table[n]]
        print("%-32s %-10s %s   (%s)" % (n, VOCAB.get(n, "?"), "; ".join(conds), sources[n]))
    return 0


def cmd_rules(a):
    for kind in a.type or PROFILES:
        for var in variants(kind):
            r = rules_of(a.src, kind, a.os[0], var)
            if r is None:
                continue
            print("## %s %s %s" % (kind, a.os[0], json.dumps(var)))
            print("\n".join(r))
    return 0


def cmd_same(a):
    diffs = 0
    for osv in a.os:
        for kind in PROFILES:
            for var in variants(kind):
                ra = rules_of(a.src, kind, osv, var, semantic=True)
                rb = rules_of(a.other, kind, osv, var, semantic=True)
                if ra is None and rb is None:
                    continue
                if ra != rb:
                    diffs += 1
                    print("DIFFERENT %s@%s %s" % (kind, osv, json.dumps(var)))
                    sa = set().union(*[x[1] for x in ra if x[0] == "allow-set"]) if ra else set()
                    sb = set().union(*[x[1] for x in rb if x[0] == "allow-set"]) if rb else set()
                    for it in sorted(sa - sb)[:a.max]:
                        print("    only in A: %s" % (" ".join(filter(None, map(str, it))))[:200])
                    for it in sorted(sb - sa)[:a.max]:
                        print("    only in B: %s" % (" ".join(filter(None, map(str, it))))[:200])
                    da = [x[1] for x in ra if x[0] == "rule"] if ra else []
                    db = [x[1] for x in rb if x[0] == "rule"] if rb else []
                    if da != db:
                        print("    deny rules differ: A %d, B %d" % (len(da), len(db)))
                    if sa == sb and da == db:
                        print("    same rules, different order around a deny rule")
    if not diffs:
        print("SAME: %d OS versions, every process type and variant" % len(a.os))
    return 1 if diffs else 0


def cmd_emit(a):
    lits = read_literals(a.src)
    passed = read_passed_params(a.src)
    os.makedirs(a.out, exist_ok=True)
    index = []
    for osv in a.os:
        for kind in PROFILES:
            text = assemble(lits, kind)
            if text is None:
                continue
            for i, var in enumerate(variants(kind)):
                if a.no_log and var.get("log"):
                    continue  # SHOULD_LOG variants make the target's sandboxd log the refused test command
                name = "%s-%s-%d" % (kind.replace("+", "_"), osv, i)
                with open(os.path.join(a.out, name + ".sb"), "w", encoding="utf-8") as f:
                    f.write(text)
                prm = params_for(kind, osv, var, passed)
                with open(os.path.join(a.out, name + ".params"), "w", encoding="utf-8") as f:
                    for k, v in prm.items():
                        f.write("%s=%s\n" % (k, v))
                index.append(name)
    with open(os.path.join(a.out, "INDEX"), "w") as f:
        f.write("\n".join(index) + "\n")
    print("wrote %d profiles to %s" % (len(index), a.out))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("src")
    c.add_argument("--ref", action="append", default=[], help="source tree of a release that shipped sandboxed")
    c.add_argument("--os", action="append", type=int, required=True, help="combined version, e.g. 1010")
    c.add_argument("--type", action="append")
    c.add_argument("--extra", action="append", help="treat this name as proven (with evidence named in the docs)")
    c.add_argument("--ref-types", action="append", help="only count these process types of the reference trees")
    c.add_argument("--names", help="the exact vocabulary of the target version (sbnames.py names --json); "
                                   "with it, a name is known exactly when that version defines it")
    c.add_argument("--json", action="store_true")
    r = sub.add_parser("rules")
    r.add_argument("src")
    r.add_argument("--os", action="append", type=int, required=True)
    r.add_argument("--type", action="append")
    s = sub.add_parser("same")
    s.add_argument("src")
    s.add_argument("other")
    s.add_argument("--max", type=int, default=12, help="differences to print per variant")
    s.add_argument("--os", action="append", type=int, required=True)
    e = sub.add_parser("emit")
    e.add_argument("src")
    e.add_argument("--os", action="append", type=int, required=True)
    e.add_argument("--out", required=True)
    e.add_argument("--no-log", action="store_true", help="leave out the variants that turn on denial logging")
    pv = sub.add_parser("proven")
    pv.add_argument("ref", nargs="+")
    pv.add_argument("--os", action="append", type=int, required=True)
    pv.add_argument("--ref-types", action="append")
    a = ap.parse_args(argv)
    try:
        return {"check": cmd_check, "rules": cmd_rules, "same": cmd_same, "emit": cmd_emit,
                "proven": cmd_proven}[a.cmd](a)
    except SyntaxError as ex:
        print("parse error: %s" % ex, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
