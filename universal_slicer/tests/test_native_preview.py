"""Preview contracts with a mocked native executable/decoder, not capability proof."""
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import native_preview as module


class NativePreviewContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.exe = self.root / "bambu.exe"
        self.exe.write_bytes(b"fake, never executed")
        self.source = self.root / "source.3mf"
        with zipfile.ZipFile(self.source, "w") as archive:
            archive.writestr("3D/model.model", "<model/>")
        self.output = self.root / "preview.png"
        self.target = {"name": "Bambu Studio", "version": "02.09.02.62", "family": "orca", "path": str(self.exe)}
        self.render_output = True
        self.decode_ok = True
        self.visible = 100
        self.colors = 8
        self.mutate = False
        self.calls = []

    def execute(self, argv, run, label, timeout):
        self.calls.append(argv)
        stdout = run / (label + ".stdout.txt")
        stdout.write_text("")
        if label == "png-render":
            if self.render_output:
                folder = Path(argv[argv.index("--outputdir")+1])
                (folder / "plate_1_0.png").write_bytes(b"not real PNG; decoder is explicitly mocked")
            if self.mutate:
                self.source.write_bytes(b"changed original")
        else:
            stdout.write_text(json.dumps({"decoded": True, "format": "PNG", "width": 512, "height": 512,
                "visible_samples": self.visible, "nonuniform": self.colors > 1, "distinct_rgba_samples": self.colors}))
        status = "completed" if label == "png-render" or self.decode_ok else "failed"
        return {"status": status, "exit_code": 0 if status == "completed" else 1,
                "stdout_path": str(stdout), "argv": list(argv)}

    def render(self):
        with patch.object(module, "_decoder", return_value="powershell.exe"), patch.object(module, "inspect_3mf", return_value={"status": "PASS"}), patch.object(module.native, "_execute", side_effect=self.execute):
            return module.render_preview(self.target, self.source, self.output, self.root)

    def test_exclusive_native_render_then_actual_decoder_contract(self):
        result = self.render()
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["input_unchanged"])
        self.assertTrue(result["executable_unchanged"])
        self.assertEqual(result["readback"]["status"], "passed")
        self.assertNotIn("--export-3mf", self.calls[0])
        self.assertNotIn("--load-settings", self.calls[0])
        self.assertTrue(self.output.exists())

    def test_exit_zero_without_png_is_failure(self):
        self.render_output = False
        result = self.render()
        self.assertEqual(result["execution"]["exit_code"], 0)
        self.assertEqual(result["status"], "failed")
        self.assertFalse(self.output.exists())

    def test_corrupt_or_blank_decoded_output_is_not_published(self):
        for flag in ("decode_ok", "visible", "colors"):
            with self.subTest(flag=flag):
                setattr(self, flag, False if flag == "decode_ok" else 0 if flag == "visible" else 1)
                result = self.render()
                self.assertEqual(result["status"], "failed")
                self.assertFalse(self.output.exists())
                self.decode_ok, self.visible, self.colors = True, 100, 8

    def test_source_mutation_cannot_yield_success(self):
        self.mutate = True
        result = self.render()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["input_unchanged"])

    def test_wrong_version_and_existing_destination_rejected(self):
        self.target["version"] = "2.9.2.63"
        with self.assertRaises(ValueError): self.render()
        self.target["version"] = "02.09.02.62"
        self.output.write_bytes(b"keep")
        with self.assertRaises(ValueError): self.render()
        self.assertEqual(self.output.read_bytes(), b"keep")
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
