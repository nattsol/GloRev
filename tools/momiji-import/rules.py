# Topic map: every block of Momiji's diff (Mozilla 153.9.0esr -> v153.9.0-1.esr-mj) gets exactly one topic.
# kind: compat   = carried in repo/patches/compat (our series)
#       excluded = kept only in repo/patches/excluded as a patch (documented in DIFFERENCES.md)
#       manifest = whole new files we do not carry, listed by blob id in repo/patches/excluded/MANIFEST
# Order of TOPICS is the series order (compat first, then excluded, then manifest).

TOPICS = [
    # id, kind, slug
    ('c-build', 'compat', 'build-old-macos-deployment-target'),
    ('c-icon', 'compat', 'app-icon-from-icns-only'),
    ('c-cocoa-base', 'compat', 'cocoa-os-version-checks-and-sdk-declarations'),
    ('c-runtime', 'compat', 'runtime-locks-threads-files-old-macos'),
    ('c-jit', 'compat', 'js-jit-executable-memory-intel-macs'),
    ('c-ipc', 'compat', 'ipc-socket-transport-and-process-launch'),
    ('c-rlbox', 'compat', 'rlbox-shared-lock-10.9-10.11'),
    ('c-clientcerts', 'compat', 'osclientcerts-old-security-apis'),
    ('c-gfx', 'compat', 'graphics-opengl-compositor-webgl'),
    ('c-fonts', 'compat', 'fonts-coretext-old-macos'),
    ('c-varfonts', 'compat', 'fonts-variable-instancing-before-10.13'),
    ('c-theme', 'compat', 'native-aqua-theme-coreui'),
    ('c-window', 'compat', 'windows-menus-input-appkit-old-macos'),
    ('c-print', 'compat', 'printing-cups-10.7-10.8'),
    ('c-a11y', 'compat', 'accessibility-old-macos'),
    ('c-startup', 'compat', 'app-startup-launch-services-old-macos'),
    ('c-media', 'compat', 'media-videotoolbox-runtime-linking-and-vda'),
    ('c-capture', 'compat', 'camera-microphone-capture-old-macos'),
    ('c-screencap', 'compat', 'screen-capture-permission-before-10.15'),
    ('c-audio', 'compat', 'audio-midi-coreaudio-old-macos'),
    ('c-updater', 'compat', 'updater-old-macos'),
    # ---- excluded (patch form) ----
    ('x-sandbox', 'excluded', 'sandbox-policies-momiji'),
    ('x-signing', 'excluded', 'extension-signing-off'),
    ('x-services', 'excluded', 'healthreport-normandy-downgrade-off'),
    ('x-soundtouch', 'excluded', 'soundtouch-outside-rlbox'),
    ('x-dyld', 'excluded', 'child-dyld-library-path'),
    ('x-crashrep', 'excluded', 'crashreporter-old-macos'),
    ('x-machost', 'excluded', 'build-host-macos-ld-classic'),
    ('x-oldrust', 'excluded', 'old-rust-compiler-shims'),
    ('x-tooling', 'excluded', 'momiji-build-tooling'),
    ('x-noeffect', 'excluded', 'no-effect-changes'),
    ('x-about', 'excluded', 'momiji-version-and-about-text'),
    # ---- manifest (whole new files, not carried) ----
    ('m-ci', 'manifest', 'momiji-ci'),
    ('m-brand', 'manifest', 'momiji-branding'),
    ('m-fonttests', 'manifest', 'legacy-font-tests'),
]

# Blocks from the legacy font patch by GitHub user HoboChen (Momiji PR #55) are recognised by content:
# a block belongs to c-varfonts when its added lines appear in that patch (see gen.py, VARFONT_PATCH).

# Staged blocks: a block whose first part belongs to an earlier topic. (path, block) -> [(topic, marker)]:
# the earlier topic takes the block's new lines up to (not including) the first line starting with marker.
STAGES = {
    ('widget/cocoa/nsCocoaUtils.mm', 8): [('c-window', '// AVAuthorizationStatus is not needed')],
    # Block 12: commit 2f997ded7351 ended GetScreenCapturePermissionState with NOT_IMPLEMENTED before 10.15;
    # commit b9a49cfe5f69 changed that to AUTHORIZED. Capture patch gets the first form, screencap the change.
    ('widget/cocoa/nsCocoaUtils.mm', 12): [('c-capture', [
        '  LOG("GetScreenCapturePermissionState(): nothing to do, not on 10.15+");\n',
        '  return NS_ERROR_NOT_IMPLEMENTED;\n', '}\n', '\n'])],
}

# Rules: (topic, path glob, selector). selector None = all blocks of the file; a list of block numbers;
# 'varfont' / 'not-varfont' = by membership in the legacy font patch. First matching rule wins.
RULES = [
    # --- manifest (whole new files) ---
    ('m-ci', '.github/workflows/*', None),
    ('m-brand', 'browser/branding/momiji/*', None),
    ('m-fonttests', 'legacy-font-tests/*', None),
    # --- excluded, by file or block ---
    ('x-about', 'browser/config/version_display.txt', None),
    ('x-about', 'browser/locales/en-US/browser/aboutDialog.ftl', None),
    ('x-signing', 'browser/app/profile/firefox.js', None),
    ('x-services', 'browser/moz.configure', None),
    ('x-audioremote', 'modules/libpref/init/StaticPrefList.yaml', [1]),
    ('c-varfonts', 'modules/libpref/init/StaticPrefList.yaml', [0]),
    ('x-soundtouch', 'toolkit/moz.configure', None),
    ('x-soundtouch', 'config/recurse.mk', None),
    ('x-soundtouch', 'security/rlbox/moz.build', None),
    ('x-soundtouch', 'media/libsoundtouch/*', None),
    ('x-soundtouch', 'dom/media/RLBoxSoundTouch*', None),
    ('x-soundtouch', 'dom/media/moz.build', None),
    ('x-soundtouch', 'dom/media/mediasink/moz.build', None),
    ('x-dyld', 'ipc/glue/GeckoChildProcessHost.cpp', [0, 1]),
    ('c-ipc', 'ipc/glue/GeckoChildProcessHost.cpp', None),
    ('x-crashrep', 'toolkit/crashreporter/*', None),
    ('x-machost', 'build/moz.configure/toolchain.configure', [2, 3, 4, 5]),
    ('c-build', 'build/moz.configure/toolchain.configure', None),
    ('x-machost', 'third_party/wasm2c/src/wast-parser.cc', None),
    ('x-machost', 'netwerk/test/http3server/moz.build', None),
    ('x-machost', 'browser/app/moz.build', None),
    ('x-machost', 'toolkit/components/telemetry/pingsender/moz.build', None),
    ('x-oldrust', 'mozglue/static/rust/*', None),
    ('x-oldrust', 'toolkit/components/kvstore/src/fs.rs', None),
    ('x-tooling', 'build/RunCbindgen.py', None),
    ('x-tooling', 'build/variables.py', None),
    ('x-tooling', 'python/mach/mach/telemetry.py', None),
    ('x-noeffect', 'third_party/rlbox/include/rlbox_noop_sandbox.hpp', None),
    ('x-noeffect', 'third_party/rlbox_wasm2c_sandbox/include/rlbox_wasm2c_tls.hpp', None),
    ('x-noeffect', 'netwerk/protocol/http/nsHttpHandler.cpp', None),
    ('x-noeffect', 'third_party/rust/autocfg/.cargo-checksum.json', None),
    ('x-noeffect', 'third_party/rust/rure/.cargo-checksum.json', None),
    ('x-noeffect', 'third_party/rust/zip/.cargo-checksum.json', None),
    ('x-noeffect', 'third_party/rust/neqo-bin/.cargo-checksum.json', None),
    ('x-noeffect', 'third_party/rust/neqo-udp/.cargo-checksum.json', None),
    ('x-noeffect', 'third_party/rust/thin-vec/.cargo-checksum.json', None),
    ('x-noeffect', 'third_party/rust/quinn-udp/.cargo-checksum.json', None),
    # --- compat ---
    ('c-build', 'build/moz.configure/warnings.configure', None),
    ('c-build', 'build/gyp.mozbuild', None),
    ('c-build', 'build/mozconfig.no-compile', None),
    ('c-build', 'toolkit/library/moz.build', None),
    ('c-build', 'third_party/rust/cc/*', None),
    ('c-icon', 'browser/app/macbuild/Contents/Info.plist.in', [0]),
    ('c-build', 'browser/app/macbuild/Contents/Info.plist.in', [1]),
    ('c-icon', 'browser/app/Makefile.in', None),
    ('c-icon', 'browser/installer/package-manifest.in', None),
    ('c-cocoa-base', 'widget/cocoa/nsCocoaFeatures.*', None),
    ('c-cocoa-base', 'widget/cocoa/SDKDeclarations.h', None),
    ('c-jit', 'js/src/jit/*', None),
    ('c-runtime', 'memory/build/*', None),
    ('c-runtime', 'mozglue/misc/*', None),
    ('c-runtime', 'xpcom/*', None),
    ('c-runtime', 'tools/profiler/*', None),
    ('c-runtime', 'dom/ipc/ProcessHangMonitor.cpp', None),
    ('c-ipc', 'ipc/*', None),
    ('c-rlbox', 'config/external/rlbox/*', None),
    ('x-sandbox', 'security/sandbox/*', None),
    ('c-clientcerts', 'security/manager/ssl/osclientcerts/*', None),
    ('c-varfonts', 'gfx/2d/LegacyMacFont*', None),
    ('c-varfonts', 'gfx/2d/moz.build', None),
    ('c-varfonts', 'gfx/harfbuzz/src/moz.build', None),
    ('c-varfonts', 'gfx/wr/wr_glyph_rasterizer/Cargo.toml', None),
    ('c-varfonts', 'gfx/2d/ScaledFontMac.*', 'varfont'),
    ('c-varfonts', 'gfx/skia/skia/src/ports/SkScalerContext_mac_ct.cpp', 'varfont'),
    ('c-varfonts', 'gfx/thebes/gfxMacFont.*', 'varfont'),
    ('c-varfonts', 'gfx/thebes/gfxPlatformMac.cpp', 'varfont'),
    ('c-varfonts', 'gfx/wr/wr_glyph_rasterizer/src/platform/macos/font.rs', 'varfont'),
    ('c-fonts', 'gfx/2d/ScaledFontMac.*', None),
    ('c-fonts', 'gfx/2d/NativeFontResourceMac.*', None),
    ('c-fonts', 'gfx/thebes/CoreTextFontList.cpp', None),
    ('c-fonts', 'gfx/thebes/gfxCoreTextShaper.*', None),
    ('c-fonts', 'gfx/thebes/gfxFontEntry.cpp', None),
    ('c-fonts', 'gfx/thebes/gfxFontUtils.h', None),
    ('c-fonts', 'gfx/thebes/gfxGraphiteShaper.*', None),
    ('c-fonts', 'gfx/thebes/gfxMacFont.*', None),
    ('c-fonts', 'gfx/thebes/gfxPlatformMac.cpp', None),
    ('c-fonts', 'gfx/skia/skia/src/ports/*', None),
    ('c-fonts', 'gfx/skia/skia/src/utils/mac/SkCTFont*', None),
    ('c-fonts', 'gfx/skia/skia/src/core/SkStrikeCache.cpp', None),
    ('c-fonts', 'gfx/wr/wr_glyph_rasterizer/*', None),
    ('c-gfx', 'gfx/*', None),
    ('c-gfx', 'dom/canvas/*', None),
    ('c-gfx', 'widget/cocoa/GfxInfo.mm', None),
    ('c-gfx', 'image/decoders/icon/mac/*', None),
    ('c-media', 'dom/media/platforms/*', None),
    ('c-capture', 'dom/media/systemservices/*', None),
    ('c-capture', 'third_party/libwebrtc/*', None),
    ('c-capture', 'dom/system/mac/nsOSPermissionRequest.mm', None),
    ('c-screencap', 'widget/cocoa/nsCocoaUtils.mm', [12]),
    ('c-capture', 'widget/cocoa/nsCocoaUtils.mm', [8, 9, 10, 11, 13, 14]),
    ('c-audio', 'third_party/rust/cubeb*', None),
    ('c-audio', 'third_party/rust/coreaudio-sys-utils/*', None),
    ('c-audio', 'third_party/rust/coremidi-sys/*', None),
    ('x-noeffect', 'media/libjpeg/*', None),
    ('c-theme', 'widget/cocoa/nsNativeTheme*', None),
    ('c-theme', 'widget/cocoa/MacThemeGeometryType.h', None),
    ('c-theme', 'widget/nsNativeTheme.*', None),
    ('c-theme', 'widget/LookAndFeel.h', None),
    ('c-theme', 'widget/nsXPLookAndFeel.cpp', None),
    ('c-theme', 'widget/cocoa/nsLookAndFeel.*', None),
    ('c-theme', 'servo/components/style/*', None),
    ('c-theme', 'browser/themes/osx/browser.css', None),
    ('c-print', 'widget/nsPrinterListCUPS.cpp', None),
    ('c-window', 'widget/*', None),
    ('c-window', 'browser/modules/SharingUtils.sys.mjs', None),
    ('c-a11y', 'accessible/*', None),
    ('c-startup', 'toolkit/xre/*', None),
    ('c-startup', 'toolkit/components/remote/*', None),
    ('c-startup', 'toolkit/modules/Troubleshoot.sys.mjs', None),
    ('c-startup', 'uriloader/*', None),
    ('c-startup', 'dom/webauthn/*', None),
    ('c-startup', 'netwerk/protocol/http/MicrosoftEntraSSOUtils.mm', None),
    ('c-updater', 'toolkit/mozapps/update/*', None),
]

# ---------------------------------------------------------------------------------------------------------------
# OS X 10.7 and 10.8 only. Dropped since 2026-12-17 (our builds target 10.9, so none of this code can run in them),
# as this excluded topic, so the proof that Mozilla + compat + excluded == Momiji keeps holding. To drop it: tools/momiji-import/drop-lion.py (sets DROP_LION, regenerates
# compat/ and excluded/, rewrites the series and DIFFERENCES.md, runs the proof).
# Left in compat on purpose, because the 10.7/10.8 branch is interleaved with code newer systems run and removing
# it needs a build to check: the IPC fallbacks in compat/0006 (close-on-exec loop, waitpid, audit-token pid), the
# Lion and Mountain Lion GL/WebGL workarounds in 0009, the OnLion/OnMountainLion branches in 0012 and 0013, and
# three Objective-C subscript rewrites that also change other text (nsLookAndFeel.mm blocks 49 and 50,
# nsTouchBar.mm block 2).
DROP_LION = True
LION_TOPIC = ('x-lion', 'excluded', 'code-only-for-os-x-10.7-10.8')
LION_RULES = [
    # VDA H.264 decoder: used only where VideoToolbox is missing (10.7)
    ('x-lion', 'dom/media/platforms/apple/AppleVDA*', None),
    ('x-lion', 'dom/media/platforms/apple/AppleVTDecoder.h', [0]),
    ('x-lion', 'dom/media/platforms/apple/AppleDecoderModule.cpp', [0, 3, 5, 7]),
    ('x-lion', 'dom/media/platforms/apple/AppleDecoderModule.h', [1]),
    ('x-lion', 'dom/media/platforms/moz.build', [1, 3]),
    # printer list through cupsGetDests before 10.9
    ('x-lion', 'widget/nsPrinterListCUPS.cpp', None),
    # Lion's malloc zone forwards realloc(NULL)
    ('x-lion', 'memory/build/Zone.c', None),
    # nib loading before 10.8 in the updater
    ('x-lion', 'toolkit/mozapps/update/updater/progressui_osx.mm', None),
    # cc crate: let a deployment target below 10.9 through (and its checksum)
    ('x-lion', 'third_party/rust/cc/*', None),
    # Objective-C subscripts written as method calls (Lion's Foundation lacks subscripting). Each block was
    # checked mechanically: turning the method calls back into subscripts gives Mozilla's text exactly.
    ('x-lion', 'accessible/mac/MOXAccessibleBase.mm', [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13]),
    ('x-lion', 'accessible/mac/MOXTextMarkerDelegate.mm', [0, 1, 2, 3, 4]),
    ('x-lion', 'accessible/mac/mozAccessible.mm', [0]),
    ('x-lion', 'accessible/xpcom/xpcAccessibleMacInterface.mm', [10, 11, 12]),
    ('x-lion', 'dom/webauthn/MacOSWebAuthnService.mm', [0]),
    ('x-lion', 'gfx/layers/NativeLayerCA.mm', [7]),
    ('x-lion', 'netwerk/protocol/http/MicrosoftEntraSSOUtils.mm', [0, 1, 2, 3, 4, 5]),
    ('x-lion', 'toolkit/components/remote/nsMacRemoteServer.mm', [0, 1]),
    ('x-lion', 'widget/cocoa/nsCocoaWindow.mm', [57, 124]),
    ('x-lion', 'widget/cocoa/nsMacDockSupport.mm', [1, 2]),
    ('x-lion', 'widget/cocoa/nsTouchBar.mm', [1, 3, 4, 5, 6, 7, 8, 9, 10, 13, 14, 16, 17, 18, 19]),
    ('x-lion', 'xpcom/base/nsMacPreferencesReader.mm', [0, 1, 2, 3, 4]),
]
# The blocks above that also carry VideoToolbox work keep that part in compat (media patch).
LION_STAGES = {
    ('dom/media/platforms/apple/AppleDecoderModule.cpp', 0): [('c-media', ('drop', ['VDA']))],
    ('dom/media/platforms/apple/AppleDecoderModule.cpp', 3): [('c-media', ('drop', ['sIsVDAAvailable']))],
    ('dom/media/platforms/apple/AppleDecoderModule.cpp', 5): [('c-media', ('drop', ['AppleVDALinker']))],
    ('dom/media/platforms/apple/AppleDecoderModule.cpp', 7): [('c-media', ('drop-range', r'else if \(sIsVDAAvailable',
                                                                            r'aParams\.mTrackingId\);'))],
    ('dom/media/platforms/apple/AppleDecoderModule.h', 1): [('c-media', ('drop', ['sIsVDAAvailable']))],
    ('dom/media/platforms/moz.build', 1): [('c-media', ('drop', ['AppleVDA']))],
}
if DROP_LION:
    TOPICS.append(LION_TOPIC)
    TOPICS.sort(key=lambda t: {'compat': 0, 'excluded': 1, 'manifest': 2}[t[1]])
    RULES[:0] = LION_RULES
    STAGES.update(LION_STAGES)

# media.cubeb.sandbox false on macOS (Momiji's default): carried as compat until hardening/sandbox-03 made Mozilla's
# audio remoting work before 10.13, then not carried (2026-12-18). Last in excluded/ so earlier numbers stay.
TOPICS.append(('x-audioremote', 'excluded', 'audio-remoting-off-macos'))
TOPICS.sort(key=lambda t: {'compat': 0, 'excluded': 1, 'manifest': 2}[t[1]])
