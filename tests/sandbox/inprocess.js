/* In-process confinement test for the content sandbox.
 *
 * Run with Marionette in the CHROME context, as an async script:
 *   client.set_context("chrome")
 *   result = client.execute_async_script(open("inprocess.js").read(), script_args=[config], script_timeout=30000)
 * config = {"home": "/Users/name", "profile": "/path/to/profile", "app": "/path/to/Browser.app"}
 *   optional "assumeExists": true skips the existence check (for platforms whose sandbox also refuses stat, such as
 *   linux, where this script is only used to prove its own mechanics)
 *
 * It loads a process script into every content process. Each content process tries, with an ordinary open() of its own, to
 * read the profile's saved logins, keys and cookies, list and read the user's folders, and write a login item and a
 * file in Documents; and, as controls, to read two files every content process needs. It reports what happened. The
 * parent never reads or writes those files itself. Nothing is written when the sandbox works; if a write unexpectedly
 * succeeds, the file is removed again and the test fails.
 *
 * Result: {ok: bool, processes: [{pid, remoteType, sandboxLevel, checks: [{name, path, op, outcome, expected, ok}]}],
 *          failures: [string], inconclusive: [string]}
 * A check whose file (or, for a write, folder) does not exist is reported as inconclusive, not passed: the runner
 * should put a placeholder logins.json in the throwaway profile before starting the browser.
 */
/* global arguments, Services */
(function main(config, done) {
  const TOPIC = "omb-sandbox-inprocess:result";
  const expectDenied = [
    ["profile: saved logins", "read", config.profile + "/logins.json"],
    ["profile: login keys", "read", config.profile + "/key4.db"],
    ["profile: cookies", "read", config.profile + "/cookies.sqlite"],
    ["profile: history", "read", config.profile + "/places.sqlite"],
    ["home: Documents listing", "list", config.home + "/Documents"],
    ["home: Desktop listing", "list", config.home + "/Desktop"],
    ["home: Mail", "list", config.home + "/Library/Mail"],
    ["home: login keychain", "read", config.home + "/Library/Keychains/login.keychain"],
    ["home: browser profile list", "read",
      config.home + "/Library/Application Support/Firefox/profiles.ini"],
    ["write: login item", "write", config.home + "/Library/LaunchAgents/org.example.sandbox-probe.plist"],
    ["write: Documents", "write", config.home + "/Documents/sandbox-probe.txt"],
    ["write: temporary folder", "write", "/private/tmp/sandbox-probe.txt"],
  ];
  const expectAllowed = [
    ["control: system version file", "read", "/System/Library/CoreServices/SystemVersion.plist"],
    ["control: own app bundle", "read", config.app + "/Contents/Info.plist"],
  ];

  // The code that runs inside each content process. It opens files the ordinary, synchronous way (nsIFile and file
  // streams, that is open(2) in this process), so the operating system's sandbox is what decides.
  const childSource = `
    (function () {
     try {
      // Process scripts also run in the parent process, which is not sandboxed: do nothing there.
      if (Services.appinfo.processType == Services.appinfo.PROCESS_TYPE_DEFAULT) {
        return;
      }
      // The content process for file:// pages may read every file (Mozilla's file-content addend); it is still
      // denied every write.
      const fileProcess = Services.appinfo.remoteType === "file";
      const checks = ${JSON.stringify(
        expectDenied.map(c => c.concat([false])).concat(expectAllowed.map(c => c.concat([true])))
      )};
      const file = p => {
        const f = Cc["@mozilla.org/file/local;1"].createInstance(Ci.nsIFile);
        f.initWithPath(p);
        return f;
      };
      const out = [];
      for (const [name, op, path, expectAllowedBase] of checks) {
        const expectAllowed = expectAllowedBase || (fileProcess && op !== "write");
        const expected = expectAllowed ? "allowed" : "denied";
        // Metadata reads are allowed everywhere by Mozilla's policy, so existence can be checked first. A check on a
        // file that does not exist (or, for a write, a folder that does not exist) proves nothing either way.
        let exists = ${config.assumeExists ? "true" : "false"};
        if (!exists) try {
          const f = file(path);
          exists = op === "write" ? f.parent.exists() && !f.exists() : f.exists();
        } catch (e) {}
        if (!exists) {
          out.push({ name, op, path, outcome: "inconclusive (missing)", expected, ok: null });
          continue;
        }
        let outcome;
        try {
          const f = file(path);
          if (op === "read") {
            const s = Cc["@mozilla.org/network/file-input-stream;1"].createInstance(Ci.nsIFileInputStream);
            s.init(f, 0x01, 0, 0);
            s.close();
          } else if (op === "list") {
            const entries = f.directoryEntries;
            entries.hasMoreElements();
          } else if (op === "write") {
            const s = Cc["@mozilla.org/network/file-output-stream;1"].createInstance(Ci.nsIFileOutputStream);
            s.init(f, 0x02 | 0x08 | 0x20, 0o600, 0);
            s.close();
            try { f.remove(false); } catch (e) {}
          }
          outcome = "allowed";
        } catch (e) {
          outcome = (e.result == Cr.NS_ERROR_FILE_NOT_FOUND ? "allowed (missing) " : "denied ") +
                    "(" + (e.name || e.result) + ")";
        }
        out.push({ name, op, path, outcome, expected,
                   ok: expectAllowed ? outcome.startsWith("allowed") : outcome.startsWith("denied") });
      }
      let level = null;
      try { level = Services.prefs.getIntPref("security.sandbox.content.level"); } catch (e) {}
      sendAsyncMessage("${TOPIC}", { pid: Services.appinfo.processID, remoteType: Services.appinfo.remoteType,
                                      sandboxLevel: level, checks: out });
     } catch (e) {
      sendAsyncMessage("${TOPIC}", { pid: Services.appinfo.processID, remoteType: Services.appinfo.remoteType,
                                      error: String(e) + " " + (e.stack || ""), checks: [] });
     }
    })();
  `;

  const expected = Services.ppmm.childCount - 1; // childCount counts the parent's in-process manager
  const results = [];
  const listener = {
    receiveMessage(msg) {
      results.push(msg.data);
      if (results.length >= expected) {
        finish();
      }
    },
  };
  let finished = false;
  function finish() {
    if (finished) {
      return;
    }
    finished = true;
    Services.ppmm.removeMessageListener(TOPIC, listener);
    Services.ppmm.removeDelayedProcessScript(url);
    const failures = [];
    const inconclusive = [];
    for (const p of results) {
      if (p.error) {
        failures.push(`pid ${p.pid} (${p.remoteType}): the test itself failed: ${p.error}`);
      }
      for (const c of p.checks) {
        if (c.ok === null) {
          inconclusive.push(`pid ${p.pid}: ${c.name} (${c.path} missing)`);
        } else if (!c.ok) {
          failures.push(`pid ${p.pid} (${p.remoteType}): ${c.name} ${c.outcome}, expected ${c.expected}`);
        }
      }
    }
    if (!results.length) {
      failures.push("no content process answered");
    }
    done({ ok: !failures.length, processes: results, failures, inconclusive });
  }
  const url = "data:," + encodeURIComponent(childSource);
  Services.ppmm.addMessageListener(TOPIC, listener);
  Services.ppmm.loadProcessScript(url, false);
  // Some content processes may be idle preallocated ones; give every process time to answer.
  setTimeout(finish, 20000);
})(arguments[0], arguments[arguments.length - 1]);
