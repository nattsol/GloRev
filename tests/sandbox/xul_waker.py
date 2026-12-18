#!/usr/bin/env python3
"""Does a built XUL carry patches/hardening/sandbox-03 (mio's wake-up event registered once on macOS)?

    python3 xul_waker.py PATH/TO/XUL     (the shipped, stripped XUL is fine; runs anywhere)

mio builds each kevent for its Waker as one 64-bit constant: filter EVFILT_USER (-10), flags, fflags. mio 1.2.4 as
Mozilla vendors it triggers with EV_ADD|EV_ONESHOT (lost on macOS before 10.13); with sandbox-03 it registers once
with EV_ADD|EV_CLEAR|EV_RECEIPT and triggers with EV_ADD|EV_RECEIPT. The constants show in the machine code wherever
the compiler inlined those functions (4 places in a 153.9.0esr XUL).

Exit 0: the registration and the patched trigger are present and the unpatched trigger absent. 1: the unpatched trigger is present. 2: neither
was found (mio's code changed; read it again).
"""
import re
import sys

# The registration is built either as one constant or as two 16-bit stores to the stack (movw $0xfff6, d(%rbp);
# movw $0x61, d(%rbp)), as in AudioIPC's EventLoop::new.
PATTERNS = {
    "unpatched trigger (EV_ADD|EV_ONESHOT + NOTE_TRIGGER)": re.compile(re.escape(bytes.fromhex("f6ff110000000001"))),
    "patched trigger (EV_ADD|EV_RECEIPT + NOTE_TRIGGER)": re.compile(re.escape(bytes.fromhex("f6ff410000000001"))),
    "registration (EV_ADD|EV_CLEAR|EV_RECEIPT)": re.compile(
        re.escape(bytes.fromhex("f6ff6100")) + b"|" + b"\x66\xc7\x45.\xf6\xff\x66\xc7\x45.\x61\x00", re.S),
}


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    data = open(sys.argv[1], "rb").read()
    counts = dict((k, len(v.findall(data))) for k, v in PATTERNS.items())
    for k, n in counts.items():
        print("%3d  %s" % (n, k))
    unpatched, patched, registered = list(counts.values())
    if unpatched:
        print("FAIL: mio's one-call trigger is in this XUL; audio remoting hangs on macOS 10.12 and earlier")
        return 1
    if not patched or not registered:
        print("UNKNOWN: the patched trigger or the registration is missing")
        return 2
    print("PASS: mio's wake-up event is registered once and triggered (sandbox-03)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
