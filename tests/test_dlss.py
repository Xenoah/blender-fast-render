# SPDX-License-Identifier: GPL-3.0-or-later
"""Test host-side NGX input checks and negative capabilities, without an SDK or scaling."""
import ctypes as C
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np


spec = importlib.util.spec_from_file_location("dlss_tested",
        Path(__file__).resolve().parents[1] / "blender_fast_render" / "dlss.py")
dlss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dlss)
UUID = "1234567890abcdef0000000000000012"


class Gate:
    """Only exercise error handling. No image data is ever generated."""
    def __init__(self):
        self.available = False
        self.opens = []
        self.closes = []
        self.resets = []

    def astra_ngx_open(self, gpu, w, h, runtime, cache, msg, size):
        self.opens.append((gpu, w, h))
        if not self.available:
            msg.value = b"DLSS SR unsupported on this adapter"
            return None
        return 1

    def astra_ngx_eval(self, handle, rgba, depth, motion, out, x, y, reset, msg, size):
        self.resets.append(reset)
        msg.value = b"Evaluation refused"
        return 0

    def astra_ngx_close(self, handle):
        self.closes.append(handle)


class HostContract(unittest.TestCase):
    def setUp(self):
        dlss.shutdown()
        dlss._load.cache_clear()
        self.color = np.ones((2, 4, 4), np.float32)
        self.depth = np.zeros((2, 4), np.float32)
        self.motion = np.zeros((2, 4, 2), np.float32)
        self.args = [self.color, self.depth, self.motion, UUID, (0.125, -0.375), 8, 4]
        self.gate = Gate()
        self.addCleanup(dlss.shutdown)

    def test_missing_and_redirected_adapter(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(dlss, "_BIN", Path(tmp).resolve()), \
             patch.object(C, "CDLL") as loader:
            self.assertFalse(dlss.probe()[0])
            filename = "astra_ngx.dll" if sys.platform == "win32" else "astra_ngx.so"
            data = Path(tmp) / filename
            data.touch()
            self.assertFalse(dlss.probe()[0])  # Missing official feature library.
            if sys.platform == "linux":
                data.unlink()
                data.symlink_to(Path(__file__).resolve())
                self.assertIn("symlinked", dlss.probe()[1])
            loader.assert_not_called()

    def test_staging_types_and_orientation(self):
        self.color[0, 2, 0] = 6  # HDR, top row
        self.motion[1, 1, 0] = -1
        arrays, jitter = dlss._prepare(self.color, self.depth, self.motion, self.args[4], 4, 2)
        self.assertEqual(jitter, self.args[4])
        self.assertEqual([a.dtype for a in arrays], [np.float16, np.float32, np.float16])
        self.assertTrue(all(a.flags.c_contiguous for a in arrays))
        self.assertEqual(arrays[0][0, 2, 0], 6)
        self.assertEqual(arrays[2][1, 1, 0], -1)

    def test_invalid_inputs_never_reach_ngx(self):
        changes = [(0, self.color.astype(np.float64)), (1, self.depth[:, :3]),
                   (2, self.color), (3, "0" * 32), (3, "invalid-uuid"), (3, None),
                   (4, (0.75, 0)), (4, (float("nan"), 0)), (5, 9), (6, 0),
                   (1, self.depth + 1.01), (1, self.depth - 0.01), (2, self.motion + np.inf),
                   (0, self.color * np.nan), (0, self.color * 0.5)]
        with patch.object(dlss, "_load") as load:
            for i, value in changes:
                args = self.args.copy()
                args[i] = value
                with self.subTest(index=i), self.assertRaises(ValueError):
                    dlss.render(*args)
            load.assert_not_called()

    def test_failed_capability_and_eval_never_return_pixels(self):
        with patch.object(dlss, "_load", return_value=(self.gate, "runtime", "cache")):
            self.assertFalse(dlss.probe(UUID, 8, 4)[0])
            self.assertEqual(self.gate.opens[0], (bytes.fromhex(UUID), 8, 4))
            with self.assertRaisesRegex(RuntimeError, "unsupported"):
                dlss.render(*self.args)
            self.assertEqual(self.gate.resets, [])
            self.gate.available = True
            self.assertTrue(dlss.probe(UUID, 8, 4)[0])
            with self.assertRaisesRegex(RuntimeError, "refused"):
                dlss.render(*self.args, reset=False)
            self.assertEqual(self.gate.resets, [1])
            self.assertEqual(self.gate.closes, [1])
            self.assertIsNone(dlss._session)

    def test_reconfigure_invalidates_session(self):
        with patch.object(dlss, "_load", return_value=(self.gate, "runtime", "cache")):
            self.gate.available = True
            for _ in range(2):
                self.assertTrue(dlss.probe(UUID, 8, 4)[0])
            self.assertEqual(len(self.gate.opens), 1)
            self.assertTrue(dlss.probe(UUID, 16, 8)[0])
            self.assertTrue(dlss.probe("f"*32, 16, 8)[0])
            self.assertEqual(len(self.gate.closes), 2)
            dlss.shutdown()
            dlss.shutdown()
            self.assertEqual(len(self.gate.closes), 3)


if __name__ == "__main__":
    unittest.main()
