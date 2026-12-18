# Name, trademarks and licence

GloRev is built from Mozilla's Firefox ESR source code with a small set of documented patches. Mozilla's licence
lets anyone do that and give the result away; Mozilla's trademark rules say the result must carry its own name and its
own artwork. This page quotes every rule that binds a rebuilt, renamed, modified browser given away free in source and
binary form, says what each rule asks of us and what it does not, and lists where the Firefox and Mozilla names may and
may not appear in the app, in this repository and in release files.

GloRev is not officially associated with Mozilla or its products. Firefox is a trademark of Mozilla.org in the
U.S. and other countries.

All sources were read on 2026-12-17. Copies of the pages as read are kept by the maintainers.

## In short

| Question | Answer |
|:--|:--|
| May we build, change and give away Firefox's code? | Yes, under the Mozilla Public License 2.0 (MPL), with the source of every changed file published under the same licence. |
| May we call it Firefox, or use the Firefox or Mozilla logos? | No. Any change at all to Firefox means the result may not use any Mozilla trademark as its name or branding. |
| May we say it is based on Firefox? | Yes, in words and truthfully ("built from Mozilla's Firefox ESR source code"), with an equally prominent statement that GloRev is not officially associated with Mozilla or its products. |
| May we use Firefox in a file name, domain, repository name, social account or icon? | No. |
| May the browser keep "Firefox" in its user agent string? | Yes. It is a compatibility token websites read, not the product's name; every Firefox-based browser sends it. |
| What does the MPL ask of us? | Publish the source of every binary we ship, under the MPL, say where it is, and keep every licence and copyright notice intact. |

## 1. The rules, quoted

### 1.1 Mozilla Public License 2.0

Source: https://www.mozilla.org/media/MPL/2.0/index.txt (sha256 `3f3d9e0024b1921b067d6f7f88deb4a60cbe7a78e76c64e3f1d7fc3b779b9d04` as read).

| Clause | Text | What it requires of us | What it does not require |
|:--|:--|:--|:--|
| 1.10 Modifications | "any file in Source Code Form that results from an addition to, deletion from, or modification of the contents of Covered Software; or (b) any new file in Source Code Form that contains any Covered Software." | Every Firefox file our patches change is a Modification and stays under the MPL. A patch file carries lines of Mozilla's code, so our patches to MPL files are under the MPL too. | New files of ours that contain no Mozilla code (build scripts, tests) are not Modifications; we may license them as we choose. |
| 2.1 Grants | "...under intellectual property rights (other than patent or trademark) Licensable by such Contributor to use, reproduce, make available, modify, display, perform, distribute, and otherwise exploit its Contributions..." | Nothing. This is the permission to build and give away. | It grants no trademark rights. |
| 2.3 Limitations | "This License does not grant any rights in the trademarks, service marks, or logos of any Contributor (except as may be necessary to comply with the notice requirements in Section 3.4)." | The name and logo question is answered by Mozilla's trademark rules, not the MPL. | |
| 3.1 Source | "All distribution of Covered Software in Source Code Form, including any Modifications that You create or to which You contribute, must be under the terms of this License. You must inform recipients that the Source Code Form of the Covered Software is governed by the terms of this License, and how they can obtain a copy of this License. You may not attempt to alter or restrict the recipients' rights in the Source Code Form." | Our patches and the patched tree are published under the MPL; the repository says so (LICENSE, README). | We need not publish Mozilla's unchanged files ourselves beyond saying exactly where they come from, but see 3.2. |
| 3.2 Executable | "(a) such Covered Software must also be made available in Source Code Form, as described in Section 3.1, and You must inform recipients of the Executable Form how they can obtain a copy of such Source Code Form by reasonable means in a timely manner, at a charge no more than the cost of distribution to the recipient; and (b) You may distribute such Executable Form under the terms of this License, or sublicense it under different terms, provided that the license for the Executable Form does not attempt to limit or alter the recipients' rights in the Source Code Form under this License." | Every release names the exact source: Mozilla's signed tarball (by version and sha256), our patch series (by git tag), and the build recipe. The release notes and the app's about:license page point there. To be safe against Mozilla moving or removing an old tarball, each release also attaches, or links to a kept copy of, the exact source tarball it was built from. | No fee may be charged for the source, and none is. |
| 3.4 Notices | "You may not remove or alter the substance of any license notices (including copyright notices, patent notices, disclaimers of warranty, or limitations of liability) contained within the Source Code Form of the Covered Software, except that You may alter any license notices to the extent required to remedy known factual inaccuracies." | Patches never delete or edit a licence header. about:license stays in the app, complete. | |
| Exhibit A | "This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy of the MPL was not distributed with this file, You can obtain one at https://mozilla.org/MPL/2.0/." and "If it is not possible or desirable to put the notice in a particular file, then You may include the notice in a location (such as a LICENSE file in a relevant directory) where a recipient would be likely to look for such a notice." | New files we put into Mozilla's tree carry this header. Files in this repository are covered by the top-level LICENSE notice and carry `SPDX-License-Identifier: MPL-2.0`. | |
| 6 and 7 | Disclaimer of warranty; limitation of liability. | We may not promise more than the MPL does on behalf of Mozilla or any other contributor (3.5). | |

Firefox also contains code under other licences (BSD, MIT, Apache 2.0, LGPL 2.1 for the FFmpeg and SoundTouch media
libraries, and others), listed in the app's about:license page. A patch to such a file is under that file's licence.
Anything we add to the app bundle (for example a compatibility library) is listed in about:license with its licence, and
docs/THIRD-PARTY.md records it.

### 1.2 Mozilla Trademark Guidelines

Source: https://www.mozilla.org/en-US/foundation/trademarks/policy/

| Rule | Text | What it requires of us |
|:--|:--|:--|
| Permission needed for everything not listed | "All other uses of a Mozilla trademark require our prior written permission. This includes any use of a Mozilla trademark in a domain name." | No Mozilla mark in our domain, ever. |
| Allowed without permission | "Use Mozilla wordmarks to explain that your software is based on Mozilla's open source code, or is compatible with Mozilla's software, in accordance with the Open Source Project Guidelines below." and "Use Mozilla wordmarks in text to truthfully refer to and/or link to unmodified Mozilla programs, products, services and technologies." | We may say in words that we are built from Firefox ESR source, and we may name Mozilla services the browser uses (add-ons site, Mozilla account, Sync) truthfully. |
| Open source projects, must | "Choose branding, logos, and trademarks that denotes your own unique identity so as to clearly signal to users that there is no affiliation with or endorsement by Mozilla." | Our own name and icon, plainly different. |
| Open source projects, must not | "Use any Mozilla trademark in connection with the user-facing name or branding of your project." and "Use any Mozilla trademark or any part of any Mozilla trademark to incorrectly suggest or give the impression your software is actually published by, affiliated with, or endorsed by Mozilla." Example given: "please do not name your project, [Something]-fox, Moz-[Something], or [Something]-zilla." | No "fox", "moz", "zilla" or "Firefox" in our name, and no Firefox-named features in our interface (section 2). |
| Open source projects, may | "State in words (not using logos or images) that your project is based on Mozilla open source technology, if that is true, as long as you also include a statement that your project is not officially associated with Mozilla or its products." The statement given: "[Brand Name] and [Product Name] are not officially associated with Mozilla or its products." "as long as you also include the statement equally prominently" | Wherever we say "based on Firefox", the non-association sentence sits next to it at the same size. |
| General: do | "Use Mozilla wordmarks only as an adjective, never as a noun or verb. Do not use them in plural or possessive forms." "Include a trademark attribution notice." Sample: "Firefox is a trademark of Mozilla.org in the U.S. and other countries." | Write "Firefox ESR source code", "the Firefox web browser"; never "Firefox's". Our README and release notes carry the attribution sentence. |
| General: don't | "Don't use Mozilla trademarks in the name of your business, product, service, app, domain name, publication, or other offering." "Don't display Mozilla trademarks more prominently than your product, service, or company name." "Don't modify Mozilla's trademarks, abbreviate them, or combine them with any other symbols, words, or images..." | "Firefox" never appears larger or earlier than our name in a heading; never "FF", "Fx" or "Firefox-legacy" style names. |
| Social media | "the name and handle of your social media account and any and all pages cannot begin with a Mozilla trademark." | If we ever open an account, it is named after GloRev. |

Mozilla's Trademarks List (https://www.mozilla.org/en-US/foundation/trademarks/list/) names, among others, Firefox,
Firefox Focus, Firefox Nightly, Foxkeh, Mozilla, Thunderbird, XUL and the Firefox and Mozilla logos, and says the list is
not complete. "Gecko", the engine's name, is treated as a trademark too (section 4).

### 1.3 Mozilla Distribution Policy

Source: https://www.mozilla.org/en-US/foundation/trademarks/distribution-policy/

| Rule | Text | What it means for us |
|:--|:--|:--|
| Modified versions | "if you make _any_ changes to Firefox or other Mozilla software, you may not redistribute that product using _any_ Mozilla trademark without Mozilla's prior written consent and, typically, a distribution agreement with Mozilla. For example, you may not distribute a modified form of Firefox and continue to call it Firefox." | We change source files, so the Firefox name is out for the product. We do not ask Mozilla for a distribution agreement. |
| What counts as a change | "Changing the default home page or adding bookmarks, Adding, modifying, or deleting source files, Adding, modifying, or deleting content from installer files, File location changes, Adding extensions, add-ons or plugins..." | Every patch we carry is such a change. |
| Unaltered copies | "You may distribute unaltered copies of Mozilla Firefox ... as long as ... You may not charge for the software ... You may not add to, remove, or change any part of the software..." | Does not apply to us: we never ship an unaltered Firefox. |

## 2. Where the Firefox and Mozilla names may and may not appear

### 2.1 In the app

| Place | Rule for GloRev | Why |
|:--|:--|:--|
| App name, Dock, menu bar, About window, window titles | GloRev only. | Modified versions may not use the name (1.3). |
| Icon, about-logo, wordmark, installer disk image background | Our own artwork only; nothing from `browser/branding/official`, nothing fox-, flame- or globe-like. What ships: the GloRev mark, an ember-coloured diamond crossed by a folded navy ribbon (`brand/art/src/glorev-mark.svg`), the name set in Inter, and every size and file made from them by `brand/art/src/make.py`. | Logos may not be used at all for a modified build (1.2); `browser/branding/official/LICENSE` says "you are not granted any trademark rights or licenses to the trademarks of the Mozilla Foundation or any party, including without limitation the Firefox name or logo." |
| Brand strings: `-brand-short-name`, `-brand-full-name`, `-brand-product-name`, `-brand-shortcut-name`, `-brand-shorter-name` | GloRev. | Same. |
| `-vendor-short-name` (brand.ftl) | Each string that uses it must be true. In Firefox 153 it appears in about ten strings, most of them naming a Mozilla service the app talks to ("Report this extension to { -vendor-short-name }", "Not allowed by { -vendor-short-name } on this site"). "Mozilla" is true there while the app sends those reports to, and takes those lists from, Mozilla. Any string that presents the vendor as the publisher of the app, or says the app sends data to it when it does not, must not say "Mozilla": change that string, or the term, and record which. | Truthful reference is allowed; implying Mozilla publishes the app is not (1.2). |
| `MOZ_APP_VENDOR` (build setting) | Our own vendor name. It is not shown in the interface on macOS, and it must not name Mozilla as the maker in any file the app writes. | Same. |
| `trademarkInfo` | Empty, or our own line. Never Mozilla's sentence about Firefox logos. | It would claim marks the app does not carry. |
| Feature names in `toolkit/locales/en-US/toolkit/branding/brandings.ftl` that are our app's own features: Firefox View, Firefox Home, Firefox Suggest, Firefox Screenshots, Firefox Translations, Firefox Profiler | Renamed in plain words: Tab View, Home, Suggestions, Screenshots, Translations, Profiler. | These are features of our app shown under a Mozilla mark (1.2, "user-facing name or branding"). LibreWolf renames exactly these (section 3). |
| Mozilla's illustrations: the fox doodles, Kit, the Firefox mascot and the Firefox logo drawn into error pages, the site privacy panel, onboarding, new-tab, messages, Tab View, Settings, backup, password-manager, private-window and developer-tools screens, and the logos of Mozilla's other products and services (Mozilla account, Monitor, Relay, VPN, Lockwise, Focus, Firefox for Android, Thunderbird, MDN, the Mozilla logo): 115 image files in Firefox 153.9's two omni.ja archives, each listed in `brand/screens.tsv` with the sha256 of Mozilla's file | Never shown. At build time `brand/render.py` puts our picture in each one's place: an illustration of ours that does that screen's job, the GloRev mark where the picture stands for the browser itself, a neutral one-colour glyph where a Mozilla service's logo marked a place the screen needs (the service keeps its name in text), or an empty picture of the same size where only a promotion, a test message or a switched-off feature used it. `tests/brand/brand_check.py` fails a build that still ships any of them. | Firefox's mascot and logo are Mozilla's brand art (Foxkeh and the Firefox logo are on Mozilla's list); showing them in our app would present it as Firefox. |
| Mozilla services the app talks to: Mozilla account, Sync, the add-ons site, Firefox Relay, Firefox Monitor, Firefox Labs | May be named as Mozilla's, as LibreWolf does ("Relay by Mozilla", "Firefox Labs by Mozilla"), only while the app really uses that Mozilla service unmodified. Named in words only: their logos are not shown (row above). | Truthful reference to an unmodified Mozilla service is allowed (1.2). Whether each service stays on is the services decision (docs/SERVICES.md). |
| Bundle identifier, profile folder, preferences domain | Our own: bundle ID from `brand/brand.conf`, never under `org.mozilla.*`; profile folder named after GloRev, never `Firefox`. | A file location of Firefox's is both a trademark use and a data hazard (two browsers sharing one profile). |
| The user agent string (`... Gecko/20100101 Firefox/153.0`) | Kept as stock. | A technical compatibility token, not a name shown as our branding; sites break without it, and every Firefox-based browser (LibreWolf, Waterfox, Floorp, Zen, Momiji) sends it. |
| `application.ini`'s Name (`Services.appinfo.name`, Mozilla's `MOZ_APP_BASENAME`), shown once, as "Name" in about:support's Application Basics table | Stays `Firefox` (read 2026-12-18, Firefox 153.9.0esr source). | It is the engine's application identifier, read where web and tool compatibility is decided: with any other value and no `MOZ_APP_UA_NAME`, the user agent drops its `Firefox/153.0` token and ends in that name (`netwerk/protocol/http/nsHttpHandler.cpp`, BuildUserAgent); WebDriver reports it as `browserName` and opens new windows only when it is `Firefox` (`remote/shared/webdriver/Capabilities.sys.mjs`, `remote/shared/WindowManager.sys.mjs`); extensions read it through `runtime.getBrowserInfo()`. On macOS it decides no folder here, because `application.ini`'s Profile is set (`Nattsol`). Our name is what the app shows everywhere it presents itself (brand strings, Dock, menus, About window). Momiji keeps `Name=Firefox` (its 153.9.0-1 `application.ini`). Mullvad Browser's developers weighed the same variable and found it also renames the binary and the build's output folder, against setting Profile alone (gitlab.torproject.org, mullvad-browser issue 5, 2022-12-21). Changing it later is one configure line (`--with-app-basename`, plus `MOZ_APP_UA_NAME=Firefox` to keep the user agent) and moves no user data; about:support's one row could also show our name through a one-line patch to `toolkit/modules/Troubleshoot.sys.mjs`. |
| Internal file names never shown as the product's name (`firefox.icns` in the source tree, `XUL`, `libmozglue.dylib`, `omni.ja`, `mozilla.cfg`) | May stay. | Not user-facing branding. The executable and the `.icns` in the shipped bundle are renamed by the brand file when the build allows it. |
| about:license, about:credits, copyright notices, licence headers | Kept complete, Mozilla's names included. | Required by MPL 3.4. |
| About window and about:support "based on" line | "Built from Mozilla Firefox ESR 153.9.0 source code. GloRev is not officially associated with Mozilla or its products." | Allowed statement plus its required companion (1.2). |
| Links to Mozilla's privacy notice or terms as if they covered our build | Pointed to our own privacy page (docs/SERVICES.md lists what the app connects to). | Mozilla's notice does not describe our build; linking it as ours would be untrue. |

### 2.2 In this repository and its README

| Place | Rule |
|:--|:--|
| Repository name, organisation name, description, topics, domain | No Mozilla mark. Description example: "GloRev: a current, secure web browser for older Macs. Built from Mozilla's Firefox ESR source code." Topics may include `firefox` only as a plain search tag in GitHub's topic list (a truthful reference), not in the name. |
| README heading and first screen | Our name first and largest. The "based on" sentence and the non-association sentence together, the same size. The attribution notice at the end. |
| Screenshots | Our app only; never Mozilla's Firefox logo or Firefox-branded pages. A Mozilla web page shown inside the browser window is fine. |
| Comparisons ("what is different from Firefox") | Allowed: truthful reference to unmodified Firefox. |

### 2.3 In release files

| Place | Rule | Example |
|:--|:--|:--|
| File names | Our name, then the Firefox ESR version only as a number. | `GloRev-153.9.0esr-macos-x86_64.zip` |
| Release title | Our name first. | `GloRev 153.9.0esr` |
| Release notes | Say which Firefox ESR release it carries, linking Mozilla's own release notes and security advisories (truthful reference), then the attribution and non-association sentences. | "Carries the security fixes of Mozilla Firefox ESR 153.9.0 (Mozilla's advisory: link)." |
| Disk image volume name and background | Our name and art only. | |

## 3. How the neighbours do it

| Project | Name and art | What they say about Firefox | Licence of their own work | Source, read 2026-12-17 |
|:--|:--|:--|:--|:--|
| LibreWolf | Own name and wolf logo. Renames Firefox-branded features: `-firefoxview-brand-name = Tab View`, `-firefox-home-brand-name = Homepage`, `-firefox-suggest-brand-name = Suggestions`, `-screenshots-brand-name = Screenshots`; keeps Mozilla services named as Mozilla's: `-relay-brand-name = Relay by Mozilla`, `-firefoxlabs-brand-name = Firefox Labs by Mozilla`. | "we are **not** affiliated with Mozilla, the creators of the Firefox web browser. The Firefox name is a trademark of the Mozilla Foundation." | MPL 2.0 for the browser source. | librewolf.net/license-disclaimers; codeberg.org/librewolf/source `l10n/en-US/toolkit/toolkit/branding/brandings.ftl` |
| Waterfox | Own name and art. | "Nothing in this licence grants you rights in the Waterfox, BrowserWorks or Mozilla trademarks, or any other party's trademarks - including the Waterfox name and logo. If you distribute a modified build, it must not carry Waterfox branding." | MPL 2.0. | waterfox.net/docs/policies/terms |
| Floorp | Own name and art. | "Floorp Browser is based on Mozilla Firefox. Floorp Browser is not affiliated with Mozilla & Mozilla Firefox." "Floorp's name is a registered trademark of Floorp's developer, and Floorp's logo is protected by copyright." | MPL 2.0. | github.com/Floorp-Projects/Floorp README |
| Zen | Own name and art. | "Zen is a firefox-based browser..." | MPL 2.0. | github.com/zen-browser/desktop README |
| GNU IceCat | Own name, chosen as a play on Firefox's. | "Ice isn't Fire and a Cat isn't a Fox, so it is clearly a different package (we don't want Mozilla blamed for our mistakes, nor cause confusion with their trademarks)". | MPL and GPL family. | gnu.org/software/gnuzilla |
| Debian (Iceweasel, 2006 to 2016) | Debian shipped Firefox renamed Iceweasel for ten years after Mozilla withdrew permission to use the Firefox name without the logo and patch approval; renamed back to Firefox in 2016 once Mozilla agreed Debian's patches need no approval. | | | en.wikipedia.org/wiki/Debian%E2%80%93Mozilla_trademark_dispute; lwn.net/Articles/676234 |
| Pale Moon | Own name and art, and in 2015 to 2016 it renamed its engine from Gecko to Goanna. No record found of Mozilla taking action against Pale Moon. | Pale Moon gave the engine rename a legal reason: "using Gecko was also identified as a legal issue by the Pale Moon team as it is a registered trademark licensed to the Mozilla Foundation by Netscape/AOL" (gHacks, 2015-06-22). Pale Moon guards its own brand strictly (palemoon.org/redist.shtml). | MPL 2.0 source; branded binaries under its own redistribution licence. | ghacks.net 2015-06-22 (archived); palemoon.org/history.shtml |
| Momiji | Own name and art; feature names such as Firefox View kept as Mozilla ships them (brandings.ftl at tag v153.9.0-1.esr-mj). | NOTICE: "This project contains code from Mozilla Firefox, which is licensed under the Mozilla Public License 2.0." | "Modifications License: MPL 2.0 (same as original)", build scripts and documentation MPL 2.0. | github.com/aobaharuki2005/momiji-web-browser NOTICE |

## 4. Other names to keep clear of

- **Gecko**: Mozilla's engine name; Pale Moon treated it as a registered mark licensed by Netscape/AOL. We may say in
  words that GloRev uses Mozilla's Gecko engine; we do not name anything of ours after it.
- **XUL, Thunderbird, Firebug, Foxkeh, Nightly, Focus**: on Mozilla's list; not used in anything of ours. Mozilla's
  "unofficial" branding in the source tree uses the name "Nightly", so our builds never fall back to it.
- **Apple's names** (Mac, macOS, OS X, Safari, Finder): used only to say which computers the app runs on ("for Macs on
  OS X 10.10 to macOS 10.14"), never in our name or icon.

## 5. Our own name and art

The code in this repository is under the MPL (LICENSE). The GloRev name and the artwork in `brand/art/` identify
the builds published from this repository. Anyone may build and publish a modified version under the MPL, with the same
two steps Mozilla asks of us: change the name and the icon (one file, `brand/brand.conf`, plus your own art in place of
ours). See brand/art/LICENSE.

## 6. What this page is not

It is our reading of Mozilla's published rules, written for this project. It is not legal advice and it is not
permission from Mozilla. If Mozilla asks us to change anything, we will.
