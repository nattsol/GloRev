#!/usr/bin/env python3
"""Tests for probe.py's wait for a child process that is still starting: python3 -m unittest discover -s tests/sandbox"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import probe  # noqa: E402


class WaitSandboxed(unittest.TestCase):
    def ask(self, sandboxed_at=None, ends_at=None, limit=15):
        t = [0.0]
        got = probe.wait_sandboxed(lambda: sandboxed_at is not None and t[0] >= sandboxed_at,
                                   lambda: ends_at is None or t[0] < ends_at, limit,
                                   now=lambda: t[0], sleep=lambda s: t.__setitem__(0, t[0] + s))
        return got, t[0]

    def test_a_child_still_starting_is_given_time(self):
        self.assertEqual(self.ask(sandboxed_at=1.0), (True, 1.0))

    def test_a_child_that_stays_unsandboxed_fails(self):
        self.assertEqual(self.ask(), (False, 15.0))

    def test_no_time_left_still_asks_once(self):
        self.assertEqual(self.ask(limit=0), (False, 0.0))

    def test_a_child_that_ended_is_not_a_failure(self):
        self.assertEqual(self.ask(ends_at=0.5), (None, 0.5))


if __name__ == "__main__":
    unittest.main()
