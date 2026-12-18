"""A small Marionette client (Firefox's remote control protocol). No dependencies.

Marionette speaks length-prefixed JSON over TCP: "<len>:<json>". Commands are
[0, id, name, params]; replies are [1, id, error, result].
"""
import json
import socket
import time


class MarionetteError(Exception):
    def __init__(self, error):
        self.error = error if isinstance(error, dict) else {"error": str(error)}
        super().__init__("%s: %s" % (self.error.get("error"), self.error.get("message", "")[:500]))

    @property
    def kind(self):
        return self.error.get("error")


class Marionette:
    def __init__(self, host="127.0.0.1", port=2828):
        self.host, self.port = host, port
        self.sock = None
        self.msg_id = 0
        self.buf = b""
        self.context = "content"
        self.default_timeout = 300

    def connect(self, timeout=90, proc_alive=None):
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            if proc_alive is not None and not proc_alive():
                raise RuntimeError("browser exited before Marionette answered")
            try:
                s = socket.create_connection((self.host, self.port), timeout=5)
                s.settimeout(self.default_timeout)
                self.sock = s
                hello = self._recv()
                if hello.get("applicationType") != "gecko":
                    raise RuntimeError("unexpected Marionette hello: %r" % hello)
                return hello
            except (OSError, ValueError, json.JSONDecodeError) as e:
                last = e
                if self.sock:
                    self.sock.close()
                    self.sock = None
                time.sleep(0.5)
        raise RuntimeError("Marionette did not answer on %s:%d within %ds (%s)" % (self.host, self.port, timeout, last))

    def _recv(self):
        while b":" not in self.buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise OSError("connection closed")
            self.buf += chunk
        n, rest = self.buf.split(b":", 1)
        n = int(n)
        while len(rest) < n:
            chunk = self.sock.recv(max(65536, n - len(rest)))
            if not chunk:
                raise OSError("connection closed")
            rest += chunk
        self.buf = rest[n:]
        return json.loads(rest[:n].decode("utf-8"))

    def send(self, name, params=None, timeout=None):
        self.msg_id += 1
        payload = json.dumps([0, self.msg_id, name, params or {}]).encode("utf-8")
        self.sock.sendall(str(len(payload)).encode() + b":" + payload)
        if timeout:
            self.sock.settimeout(timeout)
        try:
            while True:
                msg = self._recv()
                if isinstance(msg, list) and len(msg) == 4 and msg[0] == 1 and msg[1] == self.msg_id:
                    if msg[2]:
                        raise MarionetteError(msg[2])
                    r = msg[3]
                    return r.get("value", r) if isinstance(r, dict) and set(r) == {"value"} else r
        finally:
            if timeout:
                self.sock.settimeout(self.default_timeout)

    # ---- conveniences --------------------------------------------------
    def new_session(self, caps=None):
        # a page's alert or leave-page prompt must not stall the run
        c = {"unhandledPromptBehavior": "dismiss"}
        c.update(caps or {})
        return self.send("WebDriver:NewSession", {"capabilities": {"alwaysMatch": c}})

    def set_context(self, ctx):
        if ctx != self.context:
            self.send("Marionette:SetContext", {"value": ctx})
            self.context = ctx

    def set_timeouts(self, script=None, page_load=None):
        t = {}
        if script is not None:
            t["script"] = int(script * 1000)
        if page_load is not None:
            t["pageLoad"] = int(page_load * 1000)
        self.send("WebDriver:SetTimeouts", t)

    def execute(self, script, args=None, context=None, timeout=None):
        if context:
            self.set_context(context)
        return self.send("WebDriver:ExecuteScript", {"script": script, "args": args or []}, timeout=timeout)

    def execute_async(self, script, args=None, context=None, timeout=None):
        """script receives its arguments plus a final 'resolve' callback in `arguments`."""
        if context:
            self.set_context(context)
        return self.send("WebDriver:ExecuteAsyncScript", {"script": script, "args": args or []}, timeout=timeout)

    def navigate(self, url):
        self.set_context("content")
        return self.send("WebDriver:Navigate", {"url": url})

    def new_tab(self):
        self.set_context("content")
        r = self.send("WebDriver:NewWindow", {"type": "tab", "focus": True})
        self.send("WebDriver:SwitchToWindow", {"handle": r["handle"], "focus": False})
        return r["handle"]

    def handles(self):
        self.set_context("content")
        return self.send("WebDriver:GetWindowHandles")

    def switch_to(self, handle, focus=False):
        # tab handles are content-context handles; focus=True can wait forever in headless mode
        self.set_context("content")
        self.send("WebDriver:SwitchToWindow", {"handle": handle, "focus": focus})

    def screenshot(self, full=False):
        return self.send("WebDriver:TakeScreenshot", {"full": full, "hash": False})

    def quit(self, timeout=60):
        try:
            return self.send("Marionette:Quit", {"flags": ["eAttemptQuit"]}, timeout=timeout)
        except (OSError, MarionetteError) as e:
            return {"error": str(e)}

    def close(self):
        if self.sock:
            try:
                self.sock.close()
            finally:
                self.sock = None
