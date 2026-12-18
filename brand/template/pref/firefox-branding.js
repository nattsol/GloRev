/* This Source Code Form is subject to the terms of the Mozilla Public
 * License, v. 2.0. If a copy of the MPL was not distributed with this
 * file, You can obtain one at http://mozilla.org/MPL/2.0/. */

// Branding prefs, written by brand/render.py from brand/brand.conf.
// Starts from Mozilla's browser/branding/unofficial/pref/firefox-branding.js.

pref("startup.homepage_override_url", "");
pref("startup.homepage_welcome_url", "");
pref("startup.homepage_welcome_url.additional", "");
// The time interval between checks for a new version (in seconds)
pref("app.update.interval", 86400); // 24 hours
// Give the user x seconds to react before showing the big UI. default=24 hours
pref("app.update.promptWaitTime", 86400);
// Where to get the browser by hand if an update cannot install itself.
pref("app.update.url.manual", "@UPDATE_PAGE_URL@");
pref("app.update.url.details", "@UPDATE_PAGE_URL@");

// The number of days a binary is permitted to be old
// without checking for an update.  This assumes that
// app.update.checkInstallTime is true.
pref("app.update.checkInstallTime.days", 2);

// Give the user x seconds to reboot before showing a badge on the hamburger
// button. default=immediately
pref("app.update.badgeWaitTime", 0);

// Not set here, unlike Mozilla's unofficial branding: devtools.selfxss.count.
// Its stock default keeps the "paste this into the console" guard on.

// Variable web fonts before macOS 10.13 and glyph outlines before 10.10
// (compat fonts-variable-instancing-before-10.13). Each path only runs on the
// OS versions that need it.
pref("gfx.font_rendering.legacy_macos.variations", true);
pref("gfx.font_rendering.legacy_macos.outlines", true);
