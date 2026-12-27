"""Exercise launch failures without executing a provider."""
from unittest import TestCase, mock

from universal_slicer import providers


class ProviderLaunchTests(TestCase):
    def test_runtime_error_preserves_reason_and_command(self):
        provider = providers.SliceCraft(__file__)
        for error in (PermissionError("permission denied"), OSError("bad executable")):
            with self.subTest(reason=str(error)), mock.patch.object(
                    providers.subprocess, "run", side_effect=error):
                with self.assertRaises(RuntimeError) as raised:
                    provider.invoke(["help", "inspect"])
                self.assertIn("inspect", str(raised.exception))
                self.assertIn(str(error), str(raised.exception))
                self.assertIs(raised.exception.__cause__, error)
                self.assertIsNone(provider._tools)

    def test_nonzero_exit_stays_a_rejection(self):
        provider = providers.SliceCraft(__file__)
        reply = mock.Mock(returncode=7, stdout='{"error":"missing input"}')
        with mock.patch.object(providers.subprocess, "run", return_value=reply):
            with self.assertRaisesRegex(RuntimeError, "rejected the request.*missing input"):
                provider.invoke(["inspect"])
