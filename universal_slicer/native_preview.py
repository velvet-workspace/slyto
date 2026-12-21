"""Render a saved Bambu plate using its registered native PNG action.

The original executable owns camera selection and OpenGL rendering. The Windows
System.Drawing decoder reads the emitted pixels; no renderer or PNG codec is
implemented here. This is a saved-model preview, not sliced toolpath preview or
a screenshot of an active GUI.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from . import native_cli as native
from .geometry import inspect_3mf
from .native_exports import _prepare, _publish, _finish


CAMERA_VIEWS = {0: "iso", 1: "top_front", 2: "left", 3: "right", 10: "iso_1", 11: "iso_2", 12: "iso_3"}
SOURCE = {"repository": "bambulab/BambuStudio", "commit": "23a33758933e712c6041e1f8f135f7d6b50004aa",
          "files": {"src/BambuStudio.cpp": "exclusive export_png action and native GLCanvas3D renderer",
                    "src/libslic3r/PrintConfig.cpp": "export-png and camera-view CLI registration"},
          "reuse": "Invokes the installed native renderer and the existing Windows image decoder; no native code copied.",
          "license": "AGPL-3.0 native application; executable invocation only."}
_PROFILE_KEYS = {"native_settings", "native_filaments", "native_config", "profile_path", "selected_profile"}
_DECODE_SCRIPT = r'''param([Parameter(Mandatory=$true)][string]$ImagePath)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$image = $null
try {
    $image = [System.Drawing.Bitmap]::FromFile($ImagePath)
    if ($image.RawFormat.Guid -ne [System.Drawing.Imaging.ImageFormat]::Png.Guid) { throw 'Native output is not PNG' }
    if ($image.Width -ne 512 -or $image.Height -ne 512) { throw 'Native preview must be 512 by 512 pixels' }
    $colors = New-Object 'System.Collections.Generic.HashSet[int]'
    $sampled = 0
    $visible = 0
    for ($y = 0; $y -lt $image.Height; $y += 8) {
        for ($x = 0; $x -lt $image.Width; $x += 8) {
            $pixel = $image.GetPixel($x, $y)
            [void]$colors.Add($pixel.ToArgb())
            $sampled++
            if ($pixel.A -gt 0) { $visible++ }
        }
    }
    @{decoded=$true; format='PNG'; width=$image.Width; height=$image.Height;
      sampled_pixels=$sampled; visible_samples=$visible; distinct_rgba_samples=$colors.Count;
      nonuniform=($colors.Count -gt 1); decoder='Windows System.Drawing.Bitmap'} | ConvertTo-Json -Compress
} finally { if ($null -ne $image) { $image.Dispose() } }
'''


def _decoder():
    executable = shutil.which("powershell.exe")
    if not executable:
        raise native.NativeCliError("Native PNG pixel verification requires the existing Windows PowerShell/System.Drawing decoder")
    return executable


def _decode_png(path, run, decoder, timeout):
    script = run / "decode-native-png.ps1"
    script.write_text(_DECODE_SCRIPT, encoding="utf-8")
    execution = native._execute([decoder, "-NoProfile", "-NonInteractive", "-File", str(script), "-ImagePath", str(path)],
                                run, "png-decode", min(timeout, 30))
    result = {"status": "failed", "execution": execution, "script_sha256": native._sha256(script)}
    if execution["status"] != "completed":
        result["error"] = "Existing Windows decoder could not read native PNG pixels"
        return result
    data = json.loads(Path(execution["stdout_path"]).read_text(encoding="utf-8-sig"))
    checks = {"decoded_png": data.get("decoded") is True and data.get("format") == "PNG",
              "native_resolution": data.get("width") == data.get("height") == 512,
              "visible_pixels": isinstance(data.get("visible_samples"), int) and data["visible_samples"] > 0,
              "nonuniform_pixels": data.get("nonuniform") is True and data.get("distinct_rgba_samples", 0) > 1}
    result.update(status="passed" if all(checks.values()) else "failed", image=data, checks=checks,
                  scope="Decode native PNG and sample a regular pixel grid; no claim of visual or toolpath correctness.")
    return result


def render_preview(target, input_path, output_path, workspace, *, plate=1, camera_view=0, timeout=120):
    if target.get("name") != "Bambu Studio" or target.get("version") != "02.09.02.62":
        raise native.NativeCliError("Native PNG preview is source-matched only to original Bambu Studio 02.09.02.62")
    if Path(input_path).suffix.lower() != ".3mf":
        raise native.NativeCliError("Native preview requires a saved 3MF project")
    if isinstance(plate, bool) or not isinstance(plate, int) or not 1 <= plate <= 10000:
        raise native.NativeCliError("plate must be a positive one-based plate number")
    if isinstance(camera_view, bool) or camera_view not in CAMERA_VIEWS:
        raise native.NativeCliError("camera_view must be a registered Bambu native view")
    timeout = native._number(timeout, "timeout", positive=True)
    if timeout > 120:
        raise native.NativeCliError("Preview timeout must not exceed 120 seconds")
    decoder = _decoder()
    saved = inspect_3mf(input_path)
    file_target = {k: v for k, v in target.items() if k not in _PROFILE_KEYS}
    source, destination, run, datadir, result = _prepare(file_target, input_path, output_path, workspace, ".png")
    executable = Path(target["path"])
    result.update(method="stock_bambu_native_png_render", scope="saved_project_preview", profile_source="saved_project",
        executable_sha256=native._sha256(executable), source_contract=SOURCE, input_geometry=saved,
        requested={"plate": plate, "camera_view": camera_view, "view_name": CAMERA_VIEWS[camera_view]},
        native_receipt_path=str(run / "receipt.json"),
        limitations=["Saved-project plate preview only; not a screenshot, active GUI state or sliced toolpath preview.",
                     "Uses the native fixed 512 by 512 renderer and its registered camera views.",
                     "Pixel decoding/nonuniformity verifies a rendered file, not color fidelity or print readiness."])
    try:
        output_dir = run / "png"
        output_dir.mkdir()
        argv = [str(executable), "--datadir", str(datadir), "--arrange", "0", "--orient", "0",
                "--export-png", str(plate), "--camera-view", str(camera_view), "--outputdir", str(output_dir), str(source)]
        result["execution"] = native._execute(argv, run, "png-render", timeout)
        if result["execution"]["status"] != "completed":
            result["error"] = "Native PNG rendering failed"
            return result
        staged = output_dir / f"plate_{plate}_{camera_view}.png"
        candidates = sorted(p for p in output_dir.glob("*.png") if p.is_file())
        if candidates != [staged] or not staged.stat().st_size:
            result["error"] = "Native renderer did not produce exactly the requested nonempty plate/view PNG"
            result["native_outputs"] = [str(p) for p in candidates]
            return result
        result["readback"] = _decode_png(staged, run, decoder, timeout)
        if result["readback"]["status"] != "passed":
            result["error"] = "Rendered PNG pixel readback did not pass"
            return result
        result["artifact"] = _publish(staged, destination)
        result["status"] = "verified"
        return result
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
        result.update(status="failed", error=str(error))
        return result
    finally:
        try:
            result["executable_unchanged"] = native._sha256(executable) == result["executable_sha256"]
        except OSError:
            result["executable_unchanged"] = False
        if not result["executable_unchanged"]:
            result.update(status="failed", error="Native executable changed during rendering")
        _finish(result, source, run)
