#!/usr/bin/env python3
"""Rebuild the smoke suite's fixtures (all made here, no third-party content).

  OMBTest.ttf      a static font whose "A" is a solid box (web-font check: a fallback "A" has far less ink)
  OMBTestVar.ttf   the same box with a weight axis: 200 units wide at wght 100, 1000 at wght 900
  h264-aac.mp4     3 s test pattern, H.264 Baseline 160x90 + AAC-LC 440 Hz tone
  aac.m4a          3 s AAC-LC tone
  h264-silent.mp4  the same video with a digitally silent AAC track (sound checks: output opens, nothing heard)
  aac-silent.m4a   3 s digitally silent AAC-LC

Needs: fontTools (pip install fonttools) and ffmpeg with libx264.
"""
import os
import subprocess
import sys

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib.tables.TupleVariation import TupleVariation

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def box(width):
    pen = TTGlyphPen(None)
    pen.moveTo((0, 0))
    pen.lineTo((0, 700))
    pen.lineTo((width, 700))
    pen.lineTo((width, 0))
    pen.closePath()
    return pen.glyph()


def font(path, family, variable):
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder([".notdef", "A"])
    fb.setupCharacterMap({0x41: "A"})
    fb.setupGlyf({".notdef": TTGlyphPen(None).glyph(), "A": box(200 if variable else 1000)})
    fb.setupHorizontalMetrics({".notdef": (1000, 0), "A": (1000, 0)})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({"familyName": family, "styleName": "Regular"})
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    fb.setupPost()
    if variable:
        fb.setupFvar(axes=[("wght", 100, 100, 900, "Weight")], instances=[])
        deltas = [(0, 0), (0, 0), (800, 0), (800, 0)] + [(0, 0)] * 4  # 4 outline points + 4 phantom
        fb.setupGvar({"A": [TupleVariation({"wght": (0, 1.0, 1.0)}, deltas)]})
    fb.save(path)


def run(cmd):
    print("+", " ".join(cmd))
    subprocess.run(cmd, check=True)


def main():
    os.makedirs(HERE, exist_ok=True)
    font(os.path.join(HERE, "OMBTest.ttf"), "OMBTest", False)
    font(os.path.join(HERE, "OMBTestVar.ttf"), "OMBTestVar", True)
    common = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-fflags", "+bitexact"]
    run(common + ["-f", "lavfi", "-i", "testsrc=size=160x90:rate=15:duration=3",
                  "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                  "-c:v", "libx264", "-profile:v", "baseline", "-pix_fmt", "yuv420p", "-b:v", "60k",
                  "-c:a", "aac", "-b:a", "48k", "-map_metadata", "-1", "-movflags", "+faststart",
                  "-flags:v", "+bitexact", "-flags:a", "+bitexact",
                  os.path.join(HERE, "h264-aac.mp4")])
    run(common + ["-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-c:a", "aac", "-b:a", "48k",
                  "-map_metadata", "-1", "-flags:a", "+bitexact", os.path.join(HERE, "aac.m4a")])
    run(common + ["-f", "lavfi", "-i", "testsrc=size=160x90:rate=15:duration=3",
                  "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000:duration=3",
                  "-c:v", "libx264", "-profile:v", "baseline", "-pix_fmt", "yuv420p", "-b:v", "60k",
                  "-c:a", "aac", "-b:a", "48k", "-shortest", "-map_metadata", "-1", "-movflags", "+faststart",
                  "-flags:v", "+bitexact", "-flags:a", "+bitexact",
                  os.path.join(HERE, "h264-silent.mp4")])
    run(common + ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000:duration=3",
                  "-c:a", "aac", "-b:a", "48k", "-map_metadata", "-1", "-flags:a", "+bitexact",
                  os.path.join(HERE, "aac-silent.m4a")])
    for fn in sorted(os.listdir(HERE)):
        print("%8d  %s" % (os.path.getsize(os.path.join(HERE, fn)), fn))


if __name__ == "__main__":
    sys.exit(main())
