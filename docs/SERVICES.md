# Outside services: what GloRev talks to, and why

GloRev is built from Mozilla's Firefox ESR source. Firefox talks to many services run by Mozilla, Google and
others. A build that Mozilla does not make loses some of them and keeps others by accident. This page lists every
service the browser contacts by default, what we keep, what we turn off, and why. It describes the build of
153.9.0esr; each new ESR line is checked again (section 5).

The changes themselves are in `patches/hardening/services-*.patch` and `patches/hardening/services.mozconfig`.
Everything here holds on a fresh install, with no policy file added by hand.

## 1. The four protections

| Protection | Stock Firefox ESR 153 | Community build we started from | GloRev | Proof |
|:--|:--|:--|:--|:--|
| Warnings before dangerous and deceptive sites (Google Safe Browsing) | On | Off: no Google key | On, with the project's own Google key (1.1) | Google's test pages blocked (tests) |
| Only signed extensions install | On, through a setting anyone at the keyboard can switch off | Off | On, compiled in, as in Firefox Release (1.2) | `MOZ_REQUIRE_SIGNING: true` in the app; an unsigned extension refused |
| Developer-tools defaults | Browser toolbox and remote debugging off; console paste guard on | Both on; paste guard off | Same as stock (1.3) | default prefs read from the running app |
| Updates | Background updates from Mozilla | None | The browser checks our releases once a day and installs only updates signed with our keys; none is offered until one has installed on a real OS X 10.10 Mac (docs/UPDATES.md) | updater trusts only our certificates, channel id and address (static check of every release); signed update applied on a test machine |

### 1.1 Safe Browsing

**Why it stops working in a rebuilt Firefox.** The Google key is compiled in at build time
(`--with-google-safebrowsing-api-keyfile`). Without it the app carries the placeholder
`no-google-safebrowsing-api-key`, and `toolkit/components/url-classifier/SafeBrowsing.sys.mjs` clears the update and
lookup addresses of every Google provider ("Disable updates and gethash if the Google API key is missing."). The
warning pages never appear, and the setting "Block dangerous and deceptive content" stays ticked while doing nothing.

**Which Google service ESR 153 uses.** Safe Browsing API v5 (`google5` provider, `hashLists:batchGet` and
`hashes:search`), with v4 (`google4`) as fallback only if v5 is switched off. In ESR the v5 "real-time" mode and its
"global cache" are off (they are Nightly-only), so the browser downloads lists of hash prefixes and, only when a page
matches one, asks Google about that 4-byte prefix. Google learns the prefix and the computer's IP address, never the
address of the page. Google marks v4 deprecated ("Warning: The Safe Browsing APIs (v4) are deprecated.",
developers.google.com/safe-browsing/v4, page dated 2026-03-10, read 2026-12-17).

**Download checks.** Google's list of bad download addresses is served to Mozilla's key only (see "Two lists Google
keeps for Mozilla" below), so GloRev does not have it; a page on the malware or phishing lists is still
blocked before anything downloads from it. The extra remote
"application reputation" lookup (`sb-ssl.google.com/safebrowsing/clientreport/download`) is off in GloRev
(`browser.safebrowsing.downloads.remote.enabled` false). It is not part of the public Safe Browsing API; Mozilla
uses it by arrangement: "Although this part of the Safe Browsing API is not documented, they have offered it to us for
use in Firefox." (Mozilla wiki, Security/Features/Application_Reputation_Design_Doc, read 2026-12-17). With our key
it would send each download's address and hash to Google with no right to an answer.

**What other rebuilt Firefoxes do** (read 2026-12-17):

| Build | Safe Browsing | Evidence |
|:--|:--|:--|
| Debian firefox-esr | Own key, quota raised by Google | `debian/browser.mozconfig.in` (esr153 branch) passes `debian/google.key`; Debian bug 895147: quota ran out daily until a new key was registered and its project id sent to Mozilla's Safe Browsing contact, after which "Google will be happy to increase the quota" |
| Arch Linux | Own key | PKGBUILD: `--with-google-safebrowsing-api-keyfile`, "These are for Arch Linux use ONLY. For your own distribution, please get your own set of keys." |
| Fedora | Own key | `firefox.spec`: `google-api-key` source file, `--with-google-safebrowsing-api-keyfile` |
| Zen | Own key, from the build machine | `configs/common/mozconfig`: key file read from the builder's home folder if present |
| Waterfox | Own key | `browser/config/mozconfigs/macosx64/common-opt`: `--with-google-safebrowsing-api-keyfile=/builds/sb-gapi.data` |
| Floorp | Own key | its build guide passes its own key file |
| LibreWolf | Off by default | FAQ: off as a censorship concern and because a working build needs a developer key; users may turn it on |

No rebuild we found uses a proxy.

**Google's terms for a key in a browser given away free** (Safe Browsing Terms of Service, "Last modified: November 20,
2025"; Usage Restrictions page; both read 2026-12-17):

| Clause | Text | What it means for us |
|:--|:--|:--|
| Use | "Unless you have a separate agreement with Google, you may not use the Safe Browsing API for commercial purposes." and "for non-commercial use only (meaning “not for sale or revenue generating purposes”)" | A free browser with no revenue is non-commercial. Selling it, or ads in it, would change that. |
| Notice before use | "before any user begins using the service, and when displaying each warning about a particular site, you will provide attribution and conspicuous notice that the reliability and accuracy of the service cannot be guaranteed, using language similar to that found at User Warnings." | The download page carries Google's suggested sentence (below). Firefox's warning pages already say "Advisory provided by Google Safe Browsing" with the advisory link, and their wording uses "may" and "might" as Google asks. |
| Freshness | "You may not treat a URL from Google's list as an unsafe web resource ... unless your application has received from Google updated information (via the applicable API method) within the past thirty minutes." | Firefox's Safe Browsing code, unchanged, confirms a local match with a full-hash lookup (`hashes:search`) before it warns, and keeps Google's answers only as long as Google's cache times allow. |
| Quota | "Developers are allocated a default usage quota upon enabling the Safe Browsing API ... If you expect to use more than your currently allocated quota, you may request additional quota ... There is no cost for use of this API." | Measured with the project's own key: the first list download about a minute after start, then Google schedules the next one 30 minutes later (Mozilla's key is told 24 hours), plus a lookup only when a page matches a list. Google's default quota covers a few hundred daily users; ask for more before then (Debian's lesson). |
| URL data | Applies to "the Safe Browsing API's SearchUrls method" | Firefox uses `hashes:search`, which sends hash prefixes, never full addresses. |

Google's suggested notice, for the download page and README: "Google works to provide the most accurate and
up-to-date information about unsafe web resources. However, Google cannot guarantee that its information is
comprehensive and error-free: some risky sites may not be identified, and some safe sites may be identified in error."

**Options, ranked.**

| Option | Protects users | Costs | What leaks, and to whom |
|:--|:--|:--|:--|
| 1. Our own key in a Google Cloud project made for this browser (recommended) | Same lists and warnings as stock Firefox | Free; a Google account; a quota request when users grow | Hash prefixes and IP addresses to Google, as stock Firefox |
| 2. No key, Safe Browsing off and its setting hidden | None for phishing and malware; Firefox's tracking-protection lists still work | Nothing | Nothing |
| 3. A proxy of our own between the browser and Google | Same as 1 | A server to run and secure for years; it would see every user's IP and lookups | Lookups to us, our server's address to Google |
| 4. Another list provider (for example, a commercial one) | Varies | Money, and a contract | Depends on provider |

The key sits readable inside every copy of the app, as Mozilla's does in Firefox. It is restricted to the Safe
Browsing API in Google Cloud, so a copied key can do nothing else. If the key is abused, a release with a new key replaces it.

**Two lists Google keeps for Mozilla.** Firefox 153 asks for all of the `google5` lists in one request. With any
key other than Mozilla's, Google does not serve two of them: `mwb-4b` (addresses of malicious downloads, Firefox's
`goog-badbinurl-proto`) and `csdda-32b` (the download allowlist, `goog-downloadwhite-proto`). Its answer is
"The hash list named "mwb-4b" cannot be found." (HTTP 404), which fails the whole update, so no list ever arrives and
the warning pages never appear. The v4 fallback refuses the first of them too ("ThreatType is not accessible.", HTTP
403). A build with its own key therefore leaves both out of both providers (`patches/hardening/services-default-prefs.patch`):

    pref("browser.safebrowsing.provider.google5.lists", "goog-phish-proto,googpub-phish-proto,goog-malware-proto,goog-unwanted-proto,goog-harmful-proto,goog-globalcache-proto");
    pref("browser.safebrowsing.provider.google4.lists", "goog-phish-proto,googpub-phish-proto,goog-malware-proto,goog-unwanted-proto,goog-harmful-proto");

Losing them costs the check of a download's own address against Google's list of bad download addresses, and the
allowlist that lets known-good downloads skip the remote lookup (off anyway, above). Measured on Mozilla's Linux 153.9.0esr with the project's key in place of
Mozilla's: without the two lines the update fails with 404 and Google's test pages load; with them the lists arrive
and all three test pages are blocked.

**How to test it.** In the running app: `about:url-classifier` shows provider `google5` with a recent update time; the
pages `https://testsafebrowsing.appspot.com/s/phishing.html`, `.../s/malware.html` and `.../s/unwanted.html` must
open as the red warning page (document address starting `about:blocked`). On a fresh profile the first list download
comes about a minute after start (measured 67 to 84 seconds on Linux), or within seconds when an update is triggered
from `about:url-classifier`.

**Making the key** (whoever holds the project's Google account; nothing here costs money). With the `gcloud` command
line, signed in as that account:

    gcloud projects create <project-id> --name="<browser name> Safe Browsing"
    gcloud services enable safebrowsing.googleapis.com --project <project-id>
    # A new project starts with about twenty other Google services switched on (BigQuery, Cloud Storage,
    # Logging...). Switch off all but Safe Browsing:
    gcloud services list --enabled --project <project-id>
    gcloud services disable <each other service> --force --project <project-id>
    # One key per use, so each can be revoked alone (for example: release builds, a test machine):
    gcloud services api-keys create --display-name=release-builds \
      --api-target=service=safebrowsing.googleapis.com --project <project-id>

The key string is in the command's output (`keyString`). No billing account is needed, and the API Keys API does not
have to be switched on in the project. The same steps in the Cloud console: create the project; APIs and Services,
Library, enable "Safe Browsing API"; Credentials, Create credentials, API key, then API restrictions, Restrict key,
only "Safe Browsing API". Application restrictions: none (a browser cannot be restricted by site or address).

Then:

1. Keep the key outside the repository (a file, or the maintainers' secret store). GitHub's secret scanning would flag
   it in a public repository.
2. Build with `OMB_SAFEBROWSING_KEYFILE=<that file>` (read by `patches/hardening/services.mozconfig`), or give
   `release/release.py` a command that prints the key (`OMB_SAFEBROWSING_KEY_CMD`): it writes the key to a memory-backed
   file for the build and removes it when the run ends. A release build without the key fails its checks.
3. Quota: `gcloud alpha services quota list --service=safebrowsing.googleapis.com --consumer=projects/<project-id>`
   or APIs and Services, Safe Browsing API, Quotas in the console. When users grow, ask there for more, describing a
   free browser for old Macs. Request counts per key: APIs and Services, Safe Browsing API, Metrics, grouped by
   credential. The release key has a Google Cloud project to itself.
4. Revoke a key: `gcloud services api-keys delete <key uid> --project <project-id>` (`api-keys list` shows the
   uids). Google keeps a deleted key restorable for 30 days (`api-keys undelete`).

Anyone rebuilding a release to check it is byte-identical needs the same key; it can be read from the released app
(`AppConstants.sys.mjs` inside `Contents/Resources/omni.ja`).

### 1.2 Extension signing

Mozilla's configure sets signing on by default only for release and beta, not ESR
(`toolkit/moz.configure`: `return milestone.is_release_or_beta and not milestone.is_esr`). Mozilla's own ESR 153 app
has `MOZ_REQUIRE_SIGNING: false` and relies on the setting `xpinstall.signatures.required`, which anyone at the
keyboard can turn off in `about:config`. We compile signing in (`MOZ_REQUIRE_SIGNING=1`), as Firefox Release does,
because talking someone into that change is exactly the attack this browser's users face.

What still works: extensions from addons.mozilla.org (signed by Mozilla's add-ons key, which is part of the public
source); Mozilla's language packs; the browser's built-in features (built-in add-ons need no signature:
`XPIDatabase.sys.mjs`, "Temporary and built-in add-ons do not require signing."); loading an extension temporarily
from `about:debugging` for development. What stops working: installing any unsigned extension file, and turning
signing off by setting or by enterprise policy.

New extensions are picked up only from the profile (`extensions.sideloadScopes` 1), as in Firefox Release. ESR also
scans folders that other programs can write to, so an installer for something else could offer an extension.

The app keeps Firefox's application id so extensions and language packs made for Firefox install. That id is the
code name extensions are written against, not a trademark use.

### 1.3 Developer tools

In Mozilla's source, the browser toolbox and remote debugging are off only in Mozilla's own builds
(`modules/libpref/init/all.js`, under `#ifdef MOZILLA_OFFICIAL`); any other build has both on. Mozilla's template for
other brands also turns off the console's guard against pasted code (`devtools.selfxss.count` 5). Phone scammers walk
people through both. We set Mozilla's own values. We do not build with `MOZILLA_OFFICIAL`, because that switch also
turns on uploads of usage data to Mozilla, shows Mozilla's terms of use, and claims Mozilla's Safe Browsing client
name ("These names are approved by the Google Safe Browsing team.").

| Setting | Other builds | GloRev (= Mozilla's builds) |
|:--|:--|:--|
| `devtools.chrome.enabled` | true | false |
| `devtools.debugger.remote-enabled` | true | false |
| `devtools.selfxss.count` | 5 (guard off) | 0 (guard on) |
| `devtools.aboutdebugging.local-tab-debugging`, `devtools.aboutdebugging.showHiddenAddons` | true | false |
| `browser.dom.window.dump.enabled`, `devtools.console.stdout.chrome` | true | false |

One small difference remains: other builds add a Command-Option-R shortcut that restarts the browser
(`browser-development-helpers.js`). It restarts and does nothing else.

## 2. Every service contacted by default

"Kept" means as in stock Firefox ESR. Hosts are those in the 153.9.0esr default settings and the services' own code.

| Service | Run by | What it does | Our stance | Why |
|:--|:--|:--|:--|:--|
| Remote Settings (`firefox.settings.services.mozilla.com`) | Mozilla | Delivers signed data: certificate revocation (CRLite, OneCRL), intermediate certificates, the extension blocklist, tracking-protection lists, search engine list, translation models, website fixes | Kept | Security-critical. Every record is verified against Mozilla's signing root compiled into the app, so a rebuilt browser gets the same protection. |
| Certificate status (OCSP) | Each certificate authority | Checks whether a site's certificate was revoked | Kept | Security |
| Safe Browsing (`safebrowsing.googleapis.com`) | Google | Phishing, malware and unwanted-software lists | Kept, with our key | Section 1.1 |
| Download reputation (`sb-ssl.google.com`) | Google | Remote verdict on downloaded programs | Off | Section 1.1 |
| Tracking-protection lists and lookups (`shavar.services.mozilla.com`) | Mozilla | Lists of trackers, cryptominers, fingerprinters | Kept | Privacy protection; no key needed |
| Add-on updates and blocklist (`versioncheck.addons.mozilla.org`, `services.addons.mozilla.org`) | Mozilla | Updates installed extensions; blocks known-bad ones | Kept | Security |
| Mozilla-signed browser fixes (`aus5.mozilla.org`, SystemAddons) | Mozilla | Website-compatibility fixes between releases, signed by Mozilla | Kept | Compatibility; signed |
| Video plug-ins (`aus5.mozilla.org`, GMP) | Mozilla, Cisco, Google | Downloads OpenH264 (video calls) and Widevine (protected video), each verified | Kept | Needed for video calls and streaming; whether Widevine still runs on OS X 10.10 is for testing |
| Push (`push.services.mozilla.com`) | Mozilla | Site notifications and sync wake-ups | Kept | Needed by sites the user lets send notifications, and by sync |
| Captive-portal and connectivity check (`detectportal.firefox.com`) | Mozilla | Detects hotel and café Wi-Fi sign-in pages | Kept | Sends nothing but a fixed request |
| DNS over HTTPS (Mozilla's trusted resolvers) | Cloudflare and others under Mozilla's rules | Encrypted DNS where Mozilla turns it on by region | Kept | Privacy |
| Location (`www.googleapis.com/geolocation`) | Google | Network location for sites that ask | Not used | No location key in our build; on a Mac the browser asks the system's Location Services (`geo.provider.use_corelocation`), and only after the user allows a site |
| Region (`location.services.mozilla.com/v1/country`) | Mozilla | Looks up the country from the IP address, for search defaults and region-only features | Kept | Answers without a Mozilla key (measured 2026-12-17: HTTP 200 for `key=no-mozilla-api-key`). Region-based sponsored suggestions are locked off separately. |
| Mozilla accounts and Sync (`accounts.firefox.com`, `token.services.mozilla.com`) | Mozilla | Optional sign-in and sync | Kept, off until the user signs in | User's choice. Mozilla's account terms bind the user, not the browser. |
| Firefox Relay, Monitor | Mozilla | Optional email masks and breach alerts | Kept, off until the user uses them | User's choice |
| Search engines and their partner codes | Mozilla's list, via Remote Settings | Default engines and the codes Mozilla sends with searches | Kept as Mozilla ships them | Open question in 6 |
| New tab stories | Mozilla | Recommended articles on the new tab page | Kept | Mozilla's stock content |
| Sponsored new-tab shortcuts and stories (`ads.mozilla.org`, `contile.services.mozilla.com`) | Mozilla's ad partners | Paid tiles and stories | Off | Ads sold for Firefox; impressions from a browser Mozilla does not make would be counted for advertisers; paid tiles look like a person's own shortcuts |
| Sponsored address-bar suggestions (Firefox Suggest) | Mozilla's ad partners | Paid suggestions while typing (US, UK, Germany, France, Italy) | Off and locked | Same reason. Locked because the browser turns it on by region at run time. |
| Recommendations and messages (`cfr`, `messaging-experiments`) | Mozilla | Pop-up suggestions of features, extensions and Mozilla products | Off | Written for Firefox, often naming it; they would appear inside GloRev |
| Remote changes to settings: Normandy (`normandy.cdn.mozilla.net`), Nimbus rollouts | Mozilla | Mozilla changes settings in installed browsers without an update | Normandy not built; Nimbus rollouts off | Aimed at Mozilla's builds and tested there; on an old Mac they change a browser nobody tested them on, outside the release we reviewed. Normandy is compiled out (`MOZ_NORMANDY` unset, hardening/services-normandy-healthreport-off.patch); Nimbus rollouts are off by preference (`nimbus.rollouts.enabled` false). |
| Studies and experiments | Mozilla | Opt-out experiments | Not built | They need `MOZ_DATA_REPORTING`, which is unset in our build (no telemetry upload, health report, Normandy or crash reporter compiled in); `app.shield.optoutstudies.enabled` defaults to false and about:studies does not exist |
| Usage data (telemetry, Glean, health report) | Mozilla | Usage and performance data | Off, not sent; health report not built | Build Mozilla does not make: upload is compiled out (`glean_disable_upload`, `MOZ_TELEMETRY_REPORTING` unset), and the health report is not built (`MOZ_SERVICES_HEALTHREPORT` unset), so Settings shows no data-collection checkboxes. We collect nothing either. |
| Crash reports (`crash-stats.mozilla.org`) | Mozilla | Sends crash details | Not built | Mozilla's crash server is for Mozilla's builds; we run no crash server |
| Application updates (`aus5.mozilla.org`) | Mozilla | Firefox updates | Replaced by ours | docs/UPDATES.md |
| Update agent (background task) | Mozilla | Checks for updates while the browser is closed | Not built | Windows-only upstream; keeps any scheduled job off the Mac |
| Certificate-error helper (`mitmdetection.services.mozilla.com`) | Mozilla | Checks whether security software intercepts connections, only after a certificate error | Kept | Security diagnosis |

## 3. What Mozilla's policies say about a rebuilt browser using these services

The trademark and distribution reading is in docs/TRADEMARK.md (Mozilla Trademark Guidelines and Distribution Policy,
read 2026-12-17). For services:

- The Distribution Policy's rules govern use of Mozilla's names and distribution of unaltered copies. It has no clause
  on a renamed, modified build contacting Mozilla's services. Its list of changes that need permission ("Changing the
  default home page ... Adding, modifying, or deleting source files ...") applies only to distribution "using any
  Mozilla trademark", which we do not do.
- The Trademark Guidelines allow us to "Use Mozilla wordmarks in text to truthfully refer to and/or link to
  unmodified Mozilla programs, products, services and technologies." Section 2 names Mozilla's services that way.
- The Mozilla Accounts Terms of Service ("Last Updated September 16, 2026") are between Mozilla and each person with an
  account. They do not restrict which browser signs in.
- We found no published Mozilla term that forbids other builds from using Remote Settings, the add-on site, push or
  captive-portal detection. Debian, Arch, Fedora, LibreWolf, Waterfox and Zen all use them.

## 4. Remote control we keep and remote control we remove

What Mozilla can still change in a running GloRev without a release: signed Remote Settings data (revocation
lists, blocklists, website fixes, search engine list) and Mozilla-signed browser fixes. All are signed, and all are
the security or compatibility data Firefox depends on. What we remove: Normandy (not built) and Nimbus rollouts (off),
which can change any setting, and Mozilla's promotional messages.

## 5. After each ESR update

1. List every host in the new default settings and compare with the last release:
   `grep -ho 'pref("[^"]*",[[:space:]]*"https\?://[^/"]*' modules/libpref/init/all.js browser/app/profile/firefox.js | sort -u`.
2. Any new service: add a row to section 2 before release.
3. Run the services checks in `tests/` (static on the app, live on a running copy).

## 6. Open questions

- Search partner codes: Mozilla's search engine list sends Mozilla's partner codes with searches. No Mozilla term we
  read forbids a rebuilt browser from using that list unchanged, and replacing it means maintaining our own list.
  Kept for now.
