#!/usr/bin/env python3
"""Writes the update.xml the browser fetches from MOZ_APPUPDATE_URL.

One file per build target and channel offers the newest complete update. A
browser ignores an offer that is not newer than itself (same version and same
build id), so a static file serves every older install.

    make-update-xml.py --mar omb-153.9.0.complete.mar \
        --url https://example.invalid/releases/download/v153.9.0-1/omb-153.9.0.complete.mar \
        --app-version 153.9.0 --display-version 153.9.0esr --build-id 20261218000000 \
        --details-url https://example.invalid/releases/tag/v153.9.0-1 -o update.xml

--empty writes an update.xml that offers nothing (the state before the first
signed update is published, and the way to pause updates).
--test-local also accepts http://127.0.0.1 URLs, for update tests on one machine.
"""
import argparse
import os
import re
import sys
from xml.sax.saxutils import quoteattr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--empty", action="store_true")
    ap.add_argument("--mar")
    ap.add_argument("--url", help="https URL the complete MAR is downloaded from")
    ap.add_argument("--app-version", help="MOZ_APP_VERSION of the new build, e.g. 153.9.0")
    ap.add_argument("--display-version", help="shown to the user, e.g. 153.9.0esr")
    ap.add_argument("--build-id", help="14-digit build id of the new build")
    ap.add_argument("--details-url", help="release notes page")
    ap.add_argument("--type", default="minor", choices=("minor", "major"))
    ap.add_argument("--test-local", action="store_true", help="also allow http://127.0.0.1 URLs (tests)")
    ap.add_argument("-o", "--output", required=True)
    a = ap.parse_args()

    if a.empty:
        xml = '<?xml version="1.0" encoding="UTF-8"?>\n<updates>\n</updates>\n'
    else:
        for name in ("mar", "url", "app_version", "display_version", "build_id", "details_url"):
            if not getattr(a, name):
                sys.exit(f"--{name.replace('_', '-')} is required")
        ok = ("https://", "http://127.0.0.1:") if a.test_local else ("https://",)
        if not a.url.startswith(ok) or not a.details_url.startswith(ok):
            sys.exit("URLs must be https" + (" or http://127.0.0.1:" if a.test_local else ""))
        if not re.fullmatch(r"\d{14}", a.build_id):
            sys.exit("--build-id must be 14 digits")
        size = os.path.getsize(a.mar)
        update = (
            f"<update type={quoteattr(a.type)} appVersion={quoteattr(a.app_version)} "
            f"displayVersion={quoteattr(a.display_version)} buildID={quoteattr(a.build_id)} "
            f"detailsURL={quoteattr(a.details_url)}>"
        )
        patch = f'<patch type="complete" URL={quoteattr(a.url)} size="{size}"/>'
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n<updates>\n  '
            + update + "\n    " + patch + "\n  </update>\n</updates>\n"
        )
    with open(a.output, "w") as f:
        f.write(xml)
    print(a.output)


if __name__ == "__main__":
    main()
