"""Local regression checks. No model downloads, microphone or account needed."""
import importlib.util
from pathlib import Path
import queue
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import standalone_voice as voice


class DeadlineTests(unittest.TestCase):
    def simulate(self, sequence):
        """Advance a virtual clock without waiting for the real timeout."""
        events = iter(sequence)
        with patch.object(voice, "time") as clock:
            clock.monotonic.return_value = 0

            class Messages:
                def get(self, timeout):
                    delay, message = next(events)
                    if delay > timeout:
                        raise queue.Empty
                    clock.monotonic.return_value += delay
                    return message

            return voice.wait_for_result(Messages(), "tts", 120)

    def test_active_synthesis(self):
        done = {"ok": True, "result": {}}
        events = [(85, voice.TTS_STEP), (100, voice.TTS_STEP), (70, done)]
        self.assertEqual(self.simulate(events), done)

    def test_stalled_synthesis(self):
        with self.assertRaises(queue.Empty):
            self.simulate([(20, voice.TTS_STEP), (121, {"ok": True})])

    def test_finite_total_time(self):
        with self.assertRaises(queue.Empty):
            self.simulate([(100, voice.TTS_STEP)] * 10)

    def test_interrupted_worker(self):
        self.assertIsNone(self.simulate([(10, voice.TTS_STEP), (1, None)]))

    def test_stale_timer_cannot_kill_reused_worker(self):
        runtime = voice.StandaloneVoice()
        runtime._process = object()
        with patch.object(runtime, "_close_locked") as close:
            runtime._idle_close(runtime._process)
            close.assert_not_called()


@unittest.skipUnless(importlib.util.find_spec("torch"), "requires local PyTorch")
class InferenceTests(unittest.TestCase):
    def test_cpu_matches_fp32(self):
        import torch
        import voice_worker as worker
        from torch.nn import functional as F
        if not worker.cpu_kernels_available(torch):
            self.skipTest("this build uses native torch kernels")
        from torch.nn.attention import sdpa_kernel, SDPBackend
        torch.manual_seed(432)
        with torch.inference_mode():
            for shape in ((2, 3, 4, 16), (2, 3, 1, 32), (1, 1, 270, 32), (2, 2, 80, 64)):
                q, k, v = [torch.randn(*shape) for _ in range(3)]
                n = shape[-2]
                mask = torch.randint(0, 2, (shape[0], 1, n, n), dtype=torch.bool)
                mask[:, :, 0] = False
                additive = torch.zeros_like(mask, dtype=torch.float).masked_fill_(~mask, -torch.inf)
                for bias in (mask, additive, torch.randn(1, 1, 1, n), None):
                    for scale in (None, .17):
                        kw = dict(attn_mask=bias, scale=scale, is_causal=bias is None)
                        with sdpa_kernel(SDPBackend.MATH):
                            ref = F.scaled_dot_product_attention(q, k, v, **kw)
                        with worker.inference_kernels("cpu"):
                            got = F.scaled_dot_product_attention(q, k, v, **kw)
                        torch.testing.assert_close(got, ref, atol=2e-5, rtol=3e-5)
                for bias in (torch.randn(23), None):
                    w = torch.randn(23, shape[-1])
                    x = q.flatten(0, 1)
                    ref = F.linear(x, w, bias)
                    with worker.inference_kernels("cpu"):
                        got = F.linear(x, w, bias)
                    torch.testing.assert_close(got, ref, atol=2e-5, rtol=3e-5)

    def test_gpu_keeps_native_path(self):
        import voice_worker as worker
        with patch.object(worker, "cpu_kernels_available") as cpu:
            with worker.inference_kernels("cuda:0"):
                cpu.assert_not_called()


if __name__ == "__main__":
    unittest.main()
