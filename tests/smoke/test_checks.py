#!/usr/bin/env python3
"""Tests for the checks that need a Mac's audio hardware: python3 -m unittest discover -s tests/smoke"""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import checks  # noqa: E402

ASLEEP, AWAKE = "CPU Network", "CPU Graphics Audio Network"


class Driver:
    """Answers every script but those that name a word in `stuck`, which time out as a browser waiting on CoreAudio does."""

    def __init__(self, stuck=()):
        self.stuck, self.asked = stuck, []

    def execute_async(self, body, context=None, timeout=None):
        self.asked.append(body)
        if any(w in body for w in self.stuck):
            raise TimeoutError("timed out")
        return {"sandbox": {"contentSandboxLevel": 3}}


def run_with(caps, stuck=()):
    launcher = types.SimpleNamespace(system_caps=lambda: caps, browser_log=lambda tail=0: "")
    return types.SimpleNamespace(launcher=launcher, m=Driver(stuck), facts={})


class AboutSupport(unittest.TestCase):
    def test_a_sleeping_mac_is_asked_nothing_about_audio(self):
        run = run_with(ASLEEP, stuck=("Audio", "AUDIO", "Troubleshoot"))
        status, detail, data = checks.check_about_support(run)
        self.assertEqual((status, len(run.m.asked)), ("skip", 1), detail)

    def test_a_sleeping_mac_whose_graphics_info_hangs_fails(self):
        self.assertEqual(checks.check_about_support(run_with(ASLEEP, stuck=("nsIGfxInfo",)))[0], "fail")

    def test_with_the_audio_hardware_on_a_hang_fails(self):
        status, _, data = checks.check_about_support(run_with(AWAKE, stuck=("AUDIO_OUTPUT",)))
        self.assertEqual((status, data["hung_at"]), ("fail", "audio output devices"))

    def test_awake_or_not_a_mac_asks_every_step(self):
        for caps in (AWAKE, None):
            run = run_with(caps)
            self.assertEqual(checks.check_about_support(run)[0], "pass")
            self.assertEqual(len(run.m.asked), len(checks.ABOUT_SUPPORT_STEPS))


if __name__ == "__main__":
    unittest.main()
