"""Start a browser with a throwaway profile, here or on another machine over ssh.

Everything the run creates lives in one work folder (profile, downloads, logs, a start
marker). The browser always gets an explicit -profile path, so it never reads or writes
the machine's profile list. The caller removes the folder with cleanup().
"""
import os
import plistlib
import random
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

TEST_PREFS = {
    # how the suite reaches the browser
    "marionette.port": None,                         # filled in per run
    "remote.prefs.recommended": False,               # keep stock defaults (the remote agent would turn off Safe Browsing)
    # keep a test run quiet and out of the way
    "browser.shell.checkDefaultBrowser": False,      # never ask to become the default browser
    "browser.startup.homepage_override.mstone": "ignore",
    "startup.homepage_welcome_url": "about:blank",
    "startup.homepage_welcome_url.additional": "",
    "browser.startup.homepage": "about:blank",
    "browser.startup.page": 0,
    "browser.aboutwelcome.enabled": False,
    "browser.sessionstore.resume_from_crash": False,
    "toolkit.startup.max_resumed_crashes": -1,
    "browser.tabs.warnOnClose": False,
    "browser.warnOnQuit": False,
    "toolkit.telemetry.reportingpolicy.firstRun": False,
    "app.update.disabledForTesting": True,          # no update download during a test
    # downloads land in the work folder without a prompt
    "browser.download.folderList": 2,
    "browser.download.dir": None,                    # filled in per run
    "browser.download.useDownloadDir": True,
    "browser.download.always_ask_before_handling_new_types": False,
    "browser.download.alwaysOpenPanel": False,
    "browser.download.manager.addToRecentDocs": False,
}

# A sleeping Mac answers ssh only after a dark wake of 10 to 15 s: retry the connect. While a command runs,
# caffeinate holds it awake in the dark (no display wake); it ends with the command.
SSH_PATIENT = ["-o", "ConnectTimeout=15", "-o", "ConnectionAttempts=4", "-o", "ServerAliveCountMax=4"]
HOLD_AWAKE = ("command -v caffeinate >/dev/null 2>&1 && { caffeinate -s -w $$ </dev/null >/dev/null 2>&1 & }\n")

# An empty saved-logins file, so the sandbox probes have a real profile secret to be refused.
PLACEHOLDER_LOGINS = '{"nextId":1,"logins":[],"potentiallyVulnerablePasswords":[],"version":3}\n'

LAUNCH_ENV = {
    "MOZ_CRASHREPORTER_NO_REPORT": "1",   # keep minidumps, never show the crash reporter window
    "MOZ_DISABLE_AUTO_SAFE_MODE": "1",
}


def user_js(prefs):
    out = []
    for k, v in prefs.items():
        if isinstance(v, bool):
            val = "true" if v else "false"
        elif isinstance(v, int):
            val = str(v)
        else:
            val = '"%s"' % str(v).replace("\\", "\\\\").replace('"', '\\"')
        out.append('user_pref("%s", %s);' % (k, val))
    return "\n".join(out) + "\n"


def free_port():
    for _ in range(50):
        p = random.randint(20000, 60000)
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise RuntimeError("no free port")


def mac_executable(app):
    """Path of the main executable inside a .app (local path)."""
    with open(os.path.join(app, "Contents", "Info.plist"), "rb") as f:
        name = plistlib.load(f)["CFBundleExecutable"]
    return os.path.join(app, "Contents", "MacOS", name)


class LocalLauncher:
    """The browser on this machine (linux, or a Mac you are sitting at)."""

    def __init__(self, binary, workdir=None):
        if binary.endswith(".app") or binary.endswith(".app/"):
            binary = mac_executable(binary.rstrip("/"))
        self.binary = os.path.abspath(binary)
        self.platform = "mac" if sys.platform == "darwin" else "linux"
        self.workdir = workdir or tempfile.mkdtemp(prefix="omb-smoke-")
        self.profile = os.path.join(self.workdir, "profile")
        self.downloads = os.path.join(self.workdir, "downloads")
        self.proc = None
        self.port = None
        self.where = "local"

    def prepare(self, port=None, extra_prefs=None):
        os.makedirs(self.profile, exist_ok=True)
        os.makedirs(self.downloads, exist_ok=True)
        self.port = port or free_port()
        prefs = dict(TEST_PREFS, **(extra_prefs or {}))
        prefs["marionette.port"] = self.port
        prefs["browser.download.dir"] = self.downloads
        with open(os.path.join(self.profile, "user.js"), "w") as f:
            f.write(user_js(prefs))
        if not os.path.exists(os.path.join(self.profile, "logins.json")):
            with open(os.path.join(self.profile, "logins.json"), "w") as f:
                f.write(PLACEHOLDER_LOGINS)
        open(os.path.join(self.workdir, "start.marker"), "w").close()
        return self.port

    @property
    def home(self):
        return os.path.expanduser("~")

    @property
    def app(self):
        marker = ".app/Contents/MacOS/"
        return self.binary.split(marker)[0] + ".app" if marker in self.binary else None

    def run_python(self, script, args, result_file=None, timeout=180):
        """Run a Python script from this repository on the test machine; returns (exit code, output, result text)."""
        p = subprocess.run([sys.executable, script] + list(args),
                           capture_output=True, text=True, timeout=timeout)
        res = None
        if result_file and os.path.exists(result_file):
            with open(result_file) as f:
                res = f.read()
        return p.returncode, p.stdout + p.stderr, res

    def seed_profile(self, zip_path):
        """Unpack a zipped profile into the run's profile folder (call after prepare)."""
        import zipfile
        with zipfile.ZipFile(zip_path) as z:
            for n in z.namelist():
                dest = os.path.normpath(os.path.join(self.profile, n))
                if not dest.startswith(os.path.normpath(self.profile) + os.sep):
                    raise ValueError("zip entry escapes the profile: %r" % n)
            z.extractall(self.profile)

    def start(self, headless=True, extra_args=(), env=None):
        args = [self.binary, "-marionette", "-remote-allow-system-access", "-no-remote", "-new-instance",
                "-profile", self.profile]
        if headless:
            args.append("-headless")
        args += list(extra_args)
        e = dict(os.environ, **LAUNCH_ENV)
        e.update(env or {})
        self.log = open(os.path.join(self.workdir, "browser.log"), "wb")
        self.t_start = time.monotonic()
        self.proc = subprocess.Popen(args, stdout=self.log, stderr=subprocess.STDOUT, env=e,
                                     start_new_session=True)
        return self.proc.pid

    def connect_host(self):
        return "127.0.0.1", self.port

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def wait_exit(self, timeout):
        try:
            return self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None

    def kill(self):
        if self.proc is None:
            return
        # the browser was started in its own process group: end every member, even after the parent exited
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass

    def tree_rss_mb(self):
        out = subprocess.run(["ps", "-axo", "pid=,ppid=,rss="], capture_output=True, text=True).stdout
        return _tree_rss(out, self.proc.pid)

    def hang_sample(self, local_path, pid=None):
        """Thread stacks of a hung browser. Off macOS there is no sampler here: None."""
        return None

    def machine_state(self):
        """What the machine is busy with right now, as text."""
        return subprocess.run("uptime; ps -Ao pcpu,pid,comm | sort -rn | head -15", shell=True, capture_output=True,
                              text=True, timeout=60).stdout

    def tree_private_mb(self):
        """Proportional set size of the browser's processes (linux), or None."""
        if not os.path.exists("/proc"):
            return None
        out = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True).stdout
        pids = _tree_pids(out, self.proc.pid)
        total = 0
        for p in pids:
            try:
                with open("/proc/%d/smaps_rollup" % p) as f:
                    for line in f:
                        if line.startswith("Pss:"):
                            total += int(line.split()[1])
            except OSError:
                pass
        return round(total / 1024.0, 1) if total else None

    def system_free_mb(self):
        try:
            with open("/proc/meminfo") as f:
                m = dict(l.split(":", 1) for l in f)
            return round(int(m["MemAvailable"].split()[0]) / 1024.0)
        except (OSError, KeyError, ValueError):
            return None

    def leftover_processes(self):
        out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
        return [l.strip() for l in out.splitlines() if self.profile in l]

    def crash_files(self):
        found = []
        md = os.path.join(self.profile, "minidumps")
        if os.path.isdir(md):
            found += [os.path.join("profile/minidumps", f) for f in os.listdir(md)
                      if f.endswith((".dmp", ".extra"))]
        if self.platform == "mac":
            found += _mac_diag_reports(self.workdir, os.path.basename(self.binary))
        return found

    def xattr(self, path, name):
        if self.platform != "mac":
            return None
        p = subprocess.run(["xattr", "-p", name, path], capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else None

    def listdir(self, path):
        return os.listdir(path) if os.path.isdir(path) else []

    def browser_log(self, tail=4000):
        try:
            with open(os.path.join(self.workdir, "browser.log"), "rb") as f:
                return f.read()[-tail:].decode("utf-8", "replace")
        except OSError:
            return ""

    def cleanup(self, keep=False):
        self.kill()
        if keep:
            return
        for _ in range(5):
            shutil.rmtree(self.workdir, ignore_errors=True)
            if not os.path.exists(self.workdir):
                return
            time.sleep(1)
        print("warning: could not remove %s" % self.workdir, file=sys.stderr)


def _tree_rss(ps_out, root):
    kids, rss = {}, {}
    for line in ps_out.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        pid, ppid, r = int(parts[0]), int(parts[1]), int(parts[2])
        kids.setdefault(ppid, []).append(pid)
        rss[pid] = r
    total, stack, n = 0, [root], 0
    while stack:
        p = stack.pop()
        total += rss.get(p, 0)
        n += 1 if p in rss else 0
        stack += kids.get(p, [])
    return round(total / 1024.0, 1), n


def _tree_pids(ps_out, root):
    kids = {}
    for line in ps_out.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            kids.setdefault(int(parts[1]), []).append(int(parts[0]))
    out, stack = [], [root]
    while stack:
        p = stack.pop()
        out.append(p)
        stack += kids.get(p, [])
    return out


def _size_mb(s):
    s = s.strip().rstrip("+-")
    mult = {"B": 1 / 1048576.0, "K": 1 / 1024.0, "M": 1.0, "G": 1024.0}
    try:
        return float(s[:-1]) * mult[s[-1].upper()] if s and s[-1].upper() in mult else float(s) / 1048576.0
    except ValueError:
        return 0.0


def _mac_diag_reports(workdir, exe_name):
    marker = os.path.join(workdir, "start.marker")
    out = []
    for d in (os.path.expanduser("~/Library/Logs/DiagnosticReports"), "/Library/Logs/DiagnosticReports"):
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            p = os.path.join(d, f)
            if os.path.getmtime(p) >= os.path.getmtime(marker) and \
                    any(k in f for k in (exe_name, "plugin-container", "Helper", "crashhelper")):
                out.append(p)
    return out


class SshLauncher:
    """The browser on a Mac reached over ssh. Everything stays under one folder in /tmp there.

    host: an ssh destination (a Host alias in ~/.ssh/config is best).
    app:  path of the .app on that Mac.
    """

    def __init__(self, host, app, workdir=None, ssh_opts=(), nice=0, local_port=None):
        self.host, self.app = host, app.rstrip("/")
        self.nice = nice
        self.local_port = local_port  # default: the same number as on the Mac
        self.platform = "mac"
        self.where = "ssh"
        tag = "%d-%04d" % (int(time.time()), random.randint(0, 9999))
        self.workdir = workdir or "/tmp/omb-smoke-" + tag
        self.profile = self.workdir + "/profile"
        self.downloads = self.workdir + "/downloads"
        self.ctl = os.path.join(tempfile.gettempdir(), "omb-ssh-%s" % tag)
        self.ssh_opts = list(ssh_opts)
        # One shared connection (a remote Mac pays the login once). The master is opened detached in
        # _master(); every command is a client of it, so no command's output pipe is held open by the master.
        self.ssh_base = ["ssh"] + self.ssh_opts + ["-o", "ControlMaster=no", "-o", "ControlPath=" + self.ctl,
                                                   "-o", "ServerAliveInterval=15"] + SSH_PATIENT
        self._master_up = False
        self.tunnel = None
        self.pid = None
        self.port = None

    def _master(self):
        if self._master_up:
            return
        subprocess.run(["ssh"] + self.ssh_opts + SSH_PATIENT +
                       ["-o", "ControlMaster=yes", "-o", "ControlPath=" + self.ctl, "-o", "ControlPersist=600",
                        "-o", "ServerAliveInterval=15", "-N", "-f", self.host],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
        self._master_up = True

    def sh(self, script, timeout=120, check=False):
        """Run a bash script there; returns (exit code, stdout). Exit code is read from a marker
        because some ssh setups always report 0."""
        self._master()
        wrapped = "set -u\n%s%s\necho \"__OMB_RC=$?\"\n" % (HOLD_AWAKE, script)
        p = subprocess.run(self.ssh_base + [self.host, "/bin/bash", "-s"], input=wrapped,
                           capture_output=True, text=True, timeout=timeout)
        out = p.stdout
        rc = None
        if "__OMB_RC=" in out:
            out, _, tail = out.rpartition("__OMB_RC=")
            rc = int(tail.strip().split()[0])
        rc = p.returncode if rc is None else rc
        if check and rc != 0:
            raise RuntimeError("remote command failed (%s): %s %s" % (rc, out[-500:], p.stderr[-500:]))
        return rc, out

    def prepare(self, port=None, extra_prefs=None):
        self.port = port or free_port()
        prefs = dict(TEST_PREFS, **(extra_prefs or {}))
        prefs["marionette.port"] = self.port
        prefs["browser.download.dir"] = self.downloads
        js = user_js(prefs)
        q = shlex.quote
        self.sh("umask 077; mkdir -p %s %s && cat > %s/user.js <<'__OMB_EOF__'\n%s__OMB_EOF__\n"
                "[ -e %s/logins.json ] || printf '%%s\\n' %s > %s/logins.json\ntouch %s/start.marker"
                % (q(self.profile), q(self.downloads), q(self.profile), js, q(self.profile),
                   q(PLACEHOLDER_LOGINS.strip()), q(self.profile), q(self.workdir)), check=True)
        _, out = self.sh('echo "$HOME"', check=True)
        self._home = out.strip()
        _, out = self.sh("uname -s", check=True)
        if out.strip() == "Darwin":
            _, out = self.sh("/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' %s/Contents/Info.plist"
                             % q(self.app), check=True)
            self.exe_name = out.strip()
            self.binary = "%s/Contents/MacOS/%s" % (self.app, self.exe_name)
        else:  # another linux machine (used to test this ssh path): --app is the browser executable
            self.platform = "linux"
            self.binary = self.app
            self.exe_name = os.path.basename(self.app)
        return self.port

    def run_python(self, script, args, result_file=None, timeout=180):
        """Copy a Python script from this repository to the Mac's work folder and run it with the Mac's own Python
        (2.7 on old macOS); returns (exit code, output, the result file's text)."""
        q = shlex.quote
        self._master()
        remote = "%s/%s" % (self.workdir, os.path.basename(script))
        with open(script, "rb") as f:
            p = subprocess.run(self.ssh_base + [self.host, "cat > %s" % q(remote)], input=f.read(),
                               capture_output=True, timeout=120)
        if p.returncode != 0:
            return 2, "could not copy %s: %s" % (script, p.stderr[-300:]), None
        cmd = "/usr/bin/python %s %s" % (q(remote), " ".join(q(a) for a in args))
        if result_file:
            cmd += "; rc=$?; echo __OMB_RESULT__; cat %s 2>/dev/null; exit $rc" % q(result_file)
        rc, out = self.sh(cmd, timeout=timeout)
        res = None
        if "__OMB_RESULT__" in out:
            out, _, res = out.partition("__OMB_RESULT__")
        return rc, out, res

    def seed_profile(self, zip_path):
        """Send a zipped profile (small) over ssh and unpack it into the run's profile folder."""
        q = shlex.quote
        self._master()
        with open(zip_path, "rb") as f:
            data = f.read()
        p = subprocess.run(self.ssh_base + [self.host, "cat > %s/seed.zip" % q(self.workdir)], input=data,
                           capture_output=True, timeout=600)
        if p.returncode != 0:
            raise RuntimeError("could not copy the profile: %s" % p.stderr[-300:])
        self.sh("cd %s && unzip -q -o seed.zip -d %s && rm -f seed.zip" % (q(self.workdir), q(self.profile)),
                check=True)

    def start(self, headless=True, extra_args=(), env=None):
        q = shlex.quote
        e = dict(LAUNCH_ENV, **(env or {}))
        self.env = e
        envs = " ".join("%s=%s" % (k, q(v)) for k, v in e.items())
        args = ["-marionette", "-remote-allow-system-access", "-no-remote", "-new-instance", "-profile", self.profile]
        if headless:
            args.append("-headless")
        args += list(extra_args)
        # "cd X && cmd &" would background the whole list in a subshell that keeps ssh's output open
        script = ("cd %s || exit 1\nnohup %senv %s %s %s > %s/browser.log 2>&1 < /dev/null &\necho $!"
                  % (q(self.workdir), "nice -n %d " % self.nice if self.nice else "", envs, q(self.binary),
                     " ".join(q(a) for a in args), q(self.workdir)))
        # the tunnel first: it can take seconds over ssh, and must not count as the browser's start
        self.tunnel = subprocess.Popen(["ssh"] + self.ssh_opts + SSH_PATIENT + ["-N", "-o", "ExitOnForwardFailure=yes",
                                                                                "-o", "ServerAliveInterval=15",
                                                                                "-L", "%d:127.0.0.1:%d" % (
                                                                                    self.local_port or self.port,
                                                                                    self.port), self.host],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.t_start = time.monotonic()
        _, out = self.sh(script, check=True)
        self.pid = int(out.strip().split()[-1])
        if self.platform == "mac":  # no system sleep while the test browser runs (the display is not woken)
            self.sh("nohup caffeinate -s -w %d </dev/null >/dev/null 2>&1 &" % self.pid)
        return self.pid

    @property
    def home(self):
        """The home the browser sees: the fake one when CFFIXED_USER_HOME is set, else the real one."""
        return (getattr(self, "env", None) or {}).get("CFFIXED_USER_HOME") or getattr(self, "_home", None)

    def connect_host(self):
        return "127.0.0.1", self.local_port or self.port

    def alive(self):
        rc, _ = self.sh("kill -0 %d" % self.pid, timeout=30)
        return rc == 0

    def wait_exit(self, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.alive():
                return 0  # exit status of a detached process is not visible over ssh
            time.sleep(1)
        return None

    def kill(self):
        if self.pid:
            # the browser and its children: everything whose command line holds our profile path
            self.sh("pkill -9 -f -- %s 2>/dev/null; true" % shlex.quote(self.profile))
        if self.tunnel and self.tunnel.poll() is None:
            self.tunnel.terminate()

    def tree_rss_mb(self):
        _, out = self.sh("ps -axo pid=,ppid=,rss=")
        return _tree_rss(out, self.pid)

    def hang_sample(self, local_path, pid=None):
        """macOS `sample` of a hung process (the parent unless pid is given; every thread, 3 s), copied to
        local_path; the path or None."""
        pid = int(pid or self.pid or 0)
        if self.platform != "mac" or not pid:
            return None
        remote = "%s/hang-sample.txt" % self.workdir
        rc, out = self.sh("sample %d 3 -mayDie -file %s >/dev/null 2>&1; cat %s; rm -f %s" % (
            pid, shlex.quote(remote), shlex.quote(remote), shlex.quote(remote)), timeout=120)
        if rc != 0 or "Call graph" not in out:
            return None
        with open(local_path, "w") as f:
            f.write(out)
        return local_path

    def machine_state(self):
        """What the machine is busy with right now, as text: load, the busiest processes (names only), disk, memory."""
        busiest = "top -l 2 -s 2 -n 15 -o cpu -stats pid,command,cpu,time,state; iostat -d -w 1 -c 4; vm_stat; " \
                  "pmset -g therm" if self.platform == "mac" else "ps -Ao pcpu,pid,comm | sort -rn | head -15"
        return self.sh("uptime; %s; true" % busiest, timeout=60)[1]

    def tree_private_mb(self):
        """Sum of each process's own memory over the browser's processes, as top's MEM column (what Activity Monitor
        shows as Memory; OS X 10.9 and later) gives it, or None."""
        if self.platform != "mac":
            return None
        _, out = self.sh("ps -axo pid=,ppid=; echo __TOP__; top -l 1 -stats pid,mem 2>/dev/null")
        ps_out, _, top_out = out.partition("__TOP__")
        pids = set(_tree_pids(ps_out, self.pid))
        total, seen = 0.0, 0
        for line in top_out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].isdigit() and int(parts[0]) in pids and parts[1] not in ("N/A", "-"):
                total += _size_mb(parts[1])
                seen += 1
        return round(total, 1) if seen else None

    def system_caps(self):
        """macOS power capabilities ("CPU Network" in a dark wake, "CPU Graphics Audio Network" awake), or None."""
        if self.platform != "mac":
            return None
        _, out = self.sh("pmset -g systemstate | sed -n 's/Current System Capabilities are: *//p'")
        return out.strip() or None

    def system_free_mb(self):
        """Free plus inactive memory on the Mac, MB."""
        _, out = self.sh("vm_stat")
        pages = {}
        for line in out.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                try:
                    pages[k.strip()] = int(v.strip().rstrip("."))
                except ValueError:
                    pass
        if "Pages free" not in pages:
            return None
        return round((pages.get("Pages free", 0) + pages.get("Pages inactive", 0) +
                      pages.get("Pages speculative", 0)) * 4096 / 1048576.0)

    def leftover_processes(self):
        _, out = self.sh("ps -axo pid=,command= | grep -F -- %s | grep -v grep; true" % shlex.quote(self.profile))
        return [l.strip() for l in out.splitlines() if l.strip()]

    def crash_files(self):
        q = shlex.quote
        script = ("ls %s/minidumps 2>/dev/null | grep -E '\\.(dmp|extra)$' | sed 's|^|profile/minidumps/|'; "
                  "for d in \"$HOME/Library/Logs/DiagnosticReports\" /Library/Logs/DiagnosticReports; do "
                  "find \"$d\" -maxdepth 1 -newer %s/start.marker \\( -name %s -o -name '*plugin-container*' "
                  "-o -name '*Helper*' -o -name '*crashhelper*' \\) 2>/dev/null; done; true"
                  % (q(self.profile), q(self.workdir), q("*%s*" % self.exe_name)))
        if self.platform != "mac":
            script = script.split("for d in")[0] + "true"
        _, out = self.sh(script)
        return [l for l in out.splitlines() if l.strip()]

    def xattr(self, path, name):
        rc, out = self.sh("xattr -p %s %s" % (shlex.quote(name), shlex.quote(path)))
        return out.strip() if rc == 0 else None

    def listdir(self, path):
        rc, out = self.sh("ls -1 %s 2>/dev/null; true" % shlex.quote(path))
        return [l for l in out.splitlines() if l]

    def browser_log(self, tail=4000):
        _, out = self.sh("tail -c %d %s/browser.log 2>/dev/null; true" % (tail, shlex.quote(self.workdir)))
        return out

    def cleanup(self, keep=False):
        self.kill()
        if not keep:  # ACLs first: macOS protects some folders a browser creates
            self.sh("chmod -R -N %s 2>/dev/null; rm -rf %s" % (shlex.quote(self.workdir), shlex.quote(self.workdir)))
        subprocess.run(["ssh"] + self.ssh_opts + ["-o", "ControlPath=" + self.ctl, "-O", "exit", self.host],
                       capture_output=True)
