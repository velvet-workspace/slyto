from universal_slicer import providers as module

import tempfile
import unittest
from pathlib import Path
from unittest import mock


class InvokeTimeoutTests(unittest.TestCase):
    def test_timeout_becomes_runtime_error_naming_command_and_limit(self):
        seen = {}

        def fake_runner(*args, **kwargs):
            seen["timeout"] = kwargs.get("timeout")
            cmd = args[0] if args else kwargs.get("args")
            raise module.subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 120))

        with tempfile.TemporaryDirectory() as tmp:
            executable = Path(tmp).resolve() / "slicecraft"
            executable.write_bytes(b"fake-slicecraft")
            provider = module.SliceCraft(str(executable))
            command = ["slice", "--help"]
            with mock.patch("subprocess.run", fake_runner):
                with self.assertRaises(RuntimeError) as raised:
                    provider.invoke(command)

        message = str(raised.exception)
        self.assertIn("slice", message)
        self.assertIn("120", message)
        self.assertEqual(seen.get("timeout"), 120)


if __name__ == "__main__":
    unittest.main()
