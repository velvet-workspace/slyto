# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy"]
#
# [tool.orcaslicer.plugin]
# id = "velvetos-universal-slicer"
# name = "VelvetOS Slicer Control"
# description = "Connect the open Orca project to the existing VelvetOS Universal Slicer service."
# author = "VelvetOS; inspector builders by SoftFever / OrcaSlicer contributors"
# version = "0.2.0"
# type = "script"
# ///
"""AGPL-3.0: official Orca inspector builders plus a bounded VelvetOS transport.

Upstream: OrcaSlicer/OrcaSlicer f92a7c065c5718b8ef1baac1cd704df2911238f4,
sandboxes/orca_inspector_plugin_any.py, lines 49-474. The extracted builders
below are unchanged. The adapter uses normal Plugins installation/activation;
it never changes installation state or permission grants. No network, shell,
arbitrary-code operation, printing or printer upload is exposed.
"""

import json
import re
import threading
import time

import orca

try:
    import numpy as np
except Exception:
    np = None


# Soft caps so a heavy scene cannot produce an unusably large payload. When a
# cap trims output the payload says so explicitly rather than truncating silently.
MAX_OBJECTS = 50
MAX_VOLUMES = 20
MAX_INSTANCES = 20
MAX_PRESET_NAMES = 500
MAX_PREVIEW_POINTS = 4000


# --------------------------------------------------------------------------- #
# small converters — every builder returns plain JSON-able dicts/lists.
# Cast numpy scalars with float()/int(): the bridge serializes unknown types
# with str(), which would silently turn them into strings.
# --------------------------------------------------------------------------- #
def vec(v):
    return [round(float(c), 4) for c in v]


def bbox_dict(bb):
    """host.BoundingBox -> dict (or None when the box is undefined)."""
    if not bb.defined:
        return None
    return {"min": vec(bb.min), "max": vec(bb.max), "size": vec(bb.size),
            "center": vec(bb.center), "radius": round(float(bb.radius), 4)}


def enum_name(value):
    return getattr(value, "name", str(value))


def config_rows(keys, get_value):
    """Sorted [{k, v}] for a config; None values become ''. Complete, not sampled."""
    return [{"k": k, "v": "" if (v := get_value(k)) is None else str(v)}
            for k in sorted(keys)]


def preset_dict(preset):
    """Every documented host.Preset attribute, in one dict."""
    return {
        "name": preset.name,
        "alias": preset.alias,
        "label": preset.label(),
        "type": enum_name(preset.type),
        "file": preset.file,
        "bundle_id": preset.bundle_id,
        "config_key_count": len(preset.config_keys()),
        "is_default": preset.is_default,
        "is_system": preset.is_system,
        "is_user": preset.is_user(),
        "is_external": preset.is_external,
        "is_visible": preset.is_visible,
        "is_dirty": preset.is_dirty,
        "is_compatible": preset.is_compatible,
        "is_project_embedded": preset.is_project_embedded,
        "is_from_bundle": preset.is_from_bundle(),
    }


def split_config_list(value):
    """Split a serialized per-extruder option ("#FF0000;#00FF00") into parts."""
    if value is None:
        return []
    return [part.strip().strip('"') for part in str(value).split(";")]


# --------------------------------------------------------------------------- #
# section builders
# --------------------------------------------------------------------------- #
def filament_slots(bundle):
    """One entry per filament slot: the mounted preset (current_filament_presets)
    plus its color and material from the merged config."""
    cfg = bundle.full_config_value
    colors = split_config_list(cfg("filament_colour"))
    types = split_config_list(cfg("filament_type"))
    return [{"slot": i + 1,
             "color": colors[i] if i < len(colors) else "",
             "material": types[i] if i < len(types) else "",
             "preset": preset_dict(preset) if preset else None}
            for i, preset in enumerate(bundle.current_filament_presets())]


def build_overview():
    plater = orca.host.plater()
    model = orca.host.model()
    bundle = orca.host.preset_bundle()
    objects = model.objects()

    cfg = bundle.full_config_value
    filaments = filament_slots(bundle)

    printer = bundle.current_printer_preset()
    process = bundle.current_process_preset()
    return {
        "plater": {
            "project_dirty": plater.is_project_dirty(),
            "presets_dirty": plater.is_presets_dirty(),
            "in_snapshot": plater.inside_snapshot_capture(),
        },
        "stats": {
            "objects": len(objects),
            # derived from instances: ModelObject.printable is only the import-time flag
            "printable_objects": sum(1 for o in objects if printable_instance_count(o)),
            "volumes": sum(o.volume_count() for o in objects),
            "instances": sum(o.instance_count() for o in objects),
            "triangles": sum(o.facets_count() for o in objects),
            "materials": model.material_count(),
            "plate_index": model.current_plate_index(),
            "max_z": round(float(model.max_z()), 3),
            "config_keys": len(bundle.full_config_keys()),
        },
        "bbox": bbox_dict(model.bounding_box()),
        "bbox_approx": bbox_dict(model.bounding_box_approx()),
        "painted": {
            "support": model.is_fdm_support_painted(),
            "seam": model.is_seam_painted(),
            "multimaterial": model.is_mm_painted(),
            "fuzzy_skin": model.is_fuzzy_skin_painted(),
        },
        "design": {"designer": model.designer(), "design_id": model.design_id(),
                   "model_id": model.id()},
        "setup": {
            "printer": {"name": printer.name, "is_system": printer.is_system,
                        "is_dirty": printer.is_dirty},
            "process": {"name": process.name, "is_system": process.is_system,
                        "is_dirty": process.is_dirty},
            "filaments": filaments,
            "highlights": [{"k": key, "v": str(cfg(key))}
                           for key in ("printer_model", "nozzle_diameter",
                                       "printable_height", "layer_height",
                                       "sparse_infill_density", "enable_prime_tower")
                           if cfg(key) is not None],
        },
    }


# PresetCollection attribute -> label, in the order the Presets tab stacks its groups.
# The bundle also exposes sla_prints/sla_materials, omitted as OrcaSlicer has no SLA.
COLLECTIONS = [
    ("printers", "Printer"),
    ("filaments", "Filament"),
    ("prints", "Process"),
]


def build_presets():
    bundle = orca.host.preset_bundle()
    collections = []
    for attr, label in COLLECTIONS:
        coll = getattr(bundle, attr)
        names = coll.preset_names()
        selected = coll.selected_preset()
        selected_name = coll.selected_preset_name()
        shown = names[:MAX_PRESET_NAMES]
        if selected_name and selected_name not in shown:
            shown.insert(0, selected_name)   # the active preset stays pickable past the cap
        collections.append({
            "key": attr,
            "label": label,
            "size": coll.size(),
            "selected_name": selected_name,
            # selected = as saved on disk; edited = selected + unsaved modifications
            "selected": {"name": selected.name, "is_dirty": selected.is_dirty,
                         "config_key_count": len(selected.config_keys())},
            "edited": preset_dict(coll.edited_preset()),
            "names": shown,
            "truncated": max(0, len(names) - MAX_PRESET_NAMES),
        })
    return {
        "collections": collections,
        "filament_slots": filament_slots(bundle),
    }


def build_preset_config(collection_key, name):
    bundle = orca.host.preset_bundle()
    if collection_key not in {attr for attr, _ in COLLECTIONS}:
        raise ValueError(f"unknown collection {collection_key!r}")
    preset = getattr(bundle, collection_key).find_preset(name)
    if preset is None:
        raise ValueError(f"preset {name!r} not found")
    return config_rows(preset.config_keys(), preset.config_value)


def build_config():
    bundle = orca.host.preset_bundle()
    rows = config_rows(bundle.full_config_keys(), bundle.full_config_value)
    return {"rows": rows, "count": len(rows)}


def volume_dict(index, volume):
    return {
        "index": index,
        "id": volume.id(),
        "name": volume.name,
        "type": enum_name(volume.type()),
        "roles": {
            "model_part": volume.is_model_part(),
            "modifier": volume.is_modifier(),
            "negative": volume.is_negative_volume(),
            "support_enforcer": volume.is_support_enforcer(),
            "support_blocker": volume.is_support_blocker(),
        },
        "extruder": volume.extruder_id(),      # 1-based; -1 = none/inherited
        "offset": vec(volume.offset()),
        "rotation": vec(volume.rotation()),    # radians
        "scale": vec(volume.scaling_factor()),
        "mirror": vec(volume.mirror()),
        "facets": volume.facets_count(),
        "volume_mm3": round(float(volume.volume()), 3),
        "manifold": volume.is_manifold(),
        "mesh_errors": volume.mesh_errors_count(),
        "painted": {"support": volume.is_fdm_support_painted(),
                    "seam": volume.is_seam_painted(),
                    "multimaterial": volume.is_mm_painted(),
                    "fuzzy_skin": volume.is_fuzzy_skin_painted()},
        "bbox": bbox_dict(volume.bounding_box()),
        "config": config_rows(volume.config_keys(), volume.config_value),
    }


def assemble_dict(instance):
    """Assemble-view placement of one instance; needs bindings added 2026-07.
    getattr-guarded so the panel still runs on an older OrcaSlicer build."""
    if not hasattr(instance, "assemble_offset"):
        return {"available": False}
    return {
        "available": True,
        "initialized": instance.is_assemble_initialized(),
        "offset": vec(instance.assemble_offset()),
        "rotation": vec(instance.assemble_rotation()),   # radians
        "offset_to_assembly": vec(instance.offset_to_assembly()),
    }


def instance_dict(index, instance):
    return {
        "index": index,
        "id": instance.id(),
        "printable_flag": instance.printable,
        "is_printable": instance.is_printable(),  # also requires inside print volume
        "offset": vec(instance.offset()),
        "rotation": vec(instance.rotation()),      # radians
        "scale": vec(instance.scaling_factor()),
        "mirror": vec(instance.mirror()),
        "left_handed": instance.is_left_handed(),
        "bbox": bbox_dict(instance.bounding_box()),
        "assemble": assemble_dict(instance),
    }


def printable_instance_count(obj):
    """The GUI's printable toggle writes ModelInstance.printable only;
    ModelObject.printable keeps its import-time value. So an object's effective
    printable state must be derived from its instances."""
    return sum(1 for i in range(obj.instance_count()) if obj.instance(i).printable)


def object_dict(index, obj):
    volumes = [volume_dict(i, obj.volume(i))
               for i in range(min(obj.volume_count(), MAX_VOLUMES))]
    instances = [instance_dict(i, obj.instance(i))
                 for i in range(min(obj.instance_count(), MAX_INSTANCES))]
    return {
        "index": index,
        "id": obj.id(),
        "name": obj.name,
        "module_name": obj.module_name,
        "input_file": obj.input_file,
        "printable": obj.printable,       # raw import-time flag, see above
        "counts": {"volumes": obj.volume_count(), "instances": obj.instance_count(),
                   "printable_instances": printable_instance_count(obj),
                   "facets": obj.facets_count(), "parts": obj.parts_count(),
                   "materials": obj.materials_count(),
                   "mesh_errors": obj.mesh_errors_count()},
        "flags": {"multiparts": obj.is_multiparts(), "cut": obj.is_cut(),
                  "custom_layering": obj.has_custom_layering()},
        "painted": {"support": obj.is_fdm_support_painted(),
                    "seam": obj.is_seam_painted(),
                    "multimaterial": obj.is_mm_painted(),
                    "fuzzy_skin": obj.is_fuzzy_skin_painted()},
        "z_range": [round(float(obj.min_z()), 3), round(float(obj.max_z()), 3)],
        "bbox": bbox_dict(obj.bounding_box()),            # world, all instances
        "raw_bbox": bbox_dict(obj.raw_mesh_bounding_box()),  # untransformed meshes
        "config": config_rows(obj.config_keys(), obj.config_value),
        "volumes": volumes,
        "volumes_omitted": max(0, obj.volume_count() - len(volumes)),
        "instances": instances,
        "instances_omitted": max(0, obj.instance_count() - len(instances)),
    }


def build_model():
    model = orca.host.model()
    count = model.object_count()
    shown = min(count, MAX_OBJECTS)
    return {
        # carried along so the extruder swatches never depend on a stale Overview
        "filament_colors": split_config_list(
            orca.host.preset_bundle().full_config_value("filament_colour")),
        "id": model.id(),
        "object_count": count,
        "objects_omitted": count - shown,
        "material_count": model.material_count(),
        "plate_index": model.current_plate_index(),
        "max_z": round(float(model.max_z()), 3),
        "bbox": bbox_dict(model.bounding_box()),
        "bbox_approx": bbox_dict(model.bounding_box_approx()),
        "objects": [object_dict(i, model.object(i)) for i in range(shown)],
    }


def build_assembly():
    """Group objects by module_name (the assembly path recorded in the 3mf) into
    a tree, and report each instance's Assemble-view transform."""
    model = orca.host.model()
    root = {"name": "", "groups": {}, "objects": []}
    count = min(model.object_count(), MAX_OBJECTS)
    has_modules = False

    for i in range(count):
        obj = model.object(i)
        module = (obj.module_name or "").strip()
        has_modules = has_modules or bool(module)

        node = root
        for part in [p for p in re.split(r"[/\\]", module) if p]:
            node = node["groups"].setdefault(part, {"name": part, "groups": {}, "objects": []})

        instances = [{"index": j, "offset": vec(obj.instance(j).offset()),
                      "printable": obj.instance(j).printable,
                      "assemble": assemble_dict(obj.instance(j))}
                     for j in range(min(obj.instance_count(), MAX_INSTANCES))]
        bb = bbox_dict(obj.raw_mesh_bounding_box())
        node["objects"].append({"index": i, "name": obj.name,
                                "printable_instances": printable_instance_count(obj),
                                "instance_count": obj.instance_count(),
                                "size": bb["size"] if bb else None,
                                "instances": instances,
                                "instances_omitted": obj.instance_count() - len(instances)})

    def freeze(node):  # dict-of-groups -> sorted list, for stable JSON
        return {"name": node["name"],
                "groups": [freeze(node["groups"][k]) for k in sorted(node["groups"])],
                "objects": node["objects"]}

    return {"tree": freeze(root),
            "object_count": count,
            "objects_omitted": model.object_count() - count,
            "has_modules": has_modules}


def build_mesh(object_index, volume_index):
    """Heavy on purpose: full TriangleMesh access, numpy views, world-space math
    and a sampled world-space point cloud for the previews."""
    obj = orca.host.model().object(object_index)
    volume = obj.volume(volume_index)
    mesh = volume.mesh()

    data = {
        "vertex_count": mesh.vertex_count(),
        "triangle_count": mesh.triangle_count(),
        "empty": mesh.is_empty(),
        "manifold": mesh.is_manifold(),
        "volume_mm3": round(float(mesh.volume()), 3),
        "bbox": bbox_dict(mesh.bounding_box()),
        # numpy-free element access (always available, bounds-checked)
        "vertex0": vec(mesh.vertex(0)) if not mesh.is_empty() else None,
        "triangle0": list(mesh.triangle(0)) if not mesh.is_empty() else None,
        "numpy": None,
        "preview": None,
    }
    if np is None or mesh.is_empty():
        return data

    V = np.asarray(mesh.vertices())      # (N, 3) float32, read-only, zero-copy
    T = np.asarray(mesh.triangles())     # (M, 3) int32,  read-only, zero-copy
    N = np.asarray(mesh.face_normals())  # (M, 3) float32, computed copy
    tri = V[T].astype(np.float64)        # (M, 3, 3) corner positions
    area = 0.5 * np.linalg.norm(np.cross(tri[:, 1] - tri[:, 0],
                                         tri[:, 2] - tri[:, 0]), axis=1).sum()
    data["numpy"] = {
        "vertices": f"shape={V.shape} dtype={V.dtype} writeable={V.flags.writeable} "
                    f"zero_copy={V.base is not None}",
        "triangles": f"shape={T.shape} dtype={T.dtype}",
        "normals": f"shape={N.shape} dtype={N.dtype}",
        "surface_area_mm2": round(float(area), 3),
    }

    # World-space math under the first instance, using the row-vector convention
    # world = [V 1] @ (instance_matrix @ volume_matrix).T
    if obj.instance_count():
        instance = obj.instance(0)
        homog = np.c_[V.astype(np.float64), np.ones(len(V))]
        world = (homog @ (instance.matrix() @ volume.matrix()).T)[:, :3]
        sample = world[::max(1, len(world) // MAX_PREVIEW_POINTS)]
        data["numpy"]["world_bbox"] = {"min": vec(world.min(0)), "max": vec(world.max(0))}
        data["preview"] = {"points": [vec(p) for p in sample],
                           "sampled": len(sample), "total": len(world)}
        # The same mesh placed by the Assemble view (new 2026-07 API, guarded).
        if hasattr(instance, "assemble_matrix") and instance.is_assemble_initialized():
            asm = (homog @ (instance.assemble_matrix() @ volume.matrix()).T)[:, :3]
            data["numpy"]["assemble_bbox"] = {"min": vec(asm.min(0)), "max": vec(asm.max(0))}
    return data


SECTION_BUILDERS = {
    "overview": build_overview,
    "presets": build_presets,
    "config": build_config,
    "model": build_model,
    "assembly": build_assembly,
}


# VelvetOS additions begin here. The host builders above are extracted unchanged
# from OrcaSlicer's pinned official inspector example. See provenance.json.
import asyncio
import hashlib
import os
import uuid
from pathlib import Path
from datetime import datetime, timezone

CONTROL_PROTOCOL = "velvetos.universal_slicer.orca_live.v1"
CONTROL_OPERATIONS = ("state", "presets", "config", "preset_config", "mesh", "assembly", "export_copy", "configure_preset")
CONTROL_PAGE = """<!doctype html><meta charset="utf-8"><title>VelvetOS Slicer Control</title>
<style>body{font:15px system-ui;padding:20px;background:var(--orca-bg,#242424);color:var(--orca-fg,#eee)}
button{font:inherit;padding:8px 16px}#status{margin:18px 0}</style>
<h2>VelvetOS Slicer Control</h2><p id="status">Ready for commands</p>
<p>This window connects the open project to VelvetOS.</p>
<button onclick="orca.postMessage({command:'stop'})">Stop control</button>
<script>orca.onMessage(function(m){document.getElementById('status').textContent=m.message||'Ready for commands';});
setInterval(function(){orca.postMessage({command:'poll'});},300);</script>"""


def _control_private(key):
    compact = str(key).casefold().replace("_", "").replace("-", "")
    return any(part in compact for part in ("apikey", "password", "token", "secret", "accesscode"))


def _control_redact(value):
    if isinstance(value, dict):
        if "k" in value and "v" in value and _control_private(value["k"]):
            return {**value, "v": "<redacted>"}
        return {key: "<redacted>" if _control_private(key) else _control_redact(item)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_control_redact(item) for item in value]
    return value


def _control_write(path, value):
    data = json.dumps(_control_redact(value), ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    encoded = data.encode("utf-8")
    if len(encoded) > 8_000_000:
        raise ValueError("Live response exceeds the bounded response size")
    pending = path.with_suffix(path.suffix + ".writing")
    pending.write_bytes(encoded)
    pending.replace(path)


def _control_configure_arguments(arguments):
    if (not isinstance(arguments, dict) or set(arguments) != {"category", "preset_name", "slot_number", "changes"}
            or arguments["category"] not in {"process", "printer", "filament"}
            or not isinstance(arguments["preset_name"], str)):
        raise ValueError("Use a preset category, explicit preset_name, slot_number and serialized changes")
    slot = arguments["slot_number"]
    if ((arguments["category"] == "filament" and (type(slot) is not int or slot < 1))
            or (arguments["category"] != "filament" and slot is not None)):
        raise ValueError("Filament uses a 1-based slot_number; process/printer require null")
    changes = arguments["changes"]
    if (not isinstance(changes, dict) or not 1 <= len(changes) <= 200
            or any(not isinstance(key, str) or not key or _control_private(key)
                   or not isinstance(value, str) for key, value in changes.items())):
        raise ValueError("changes must contain 1 to 200 nonprivate native keys and serialized string values")


def _control_preset_snapshot(arguments):
    """UI-callback-only read; no native preset pointer escapes this call."""
    bundle = orca.host.preset_bundle()
    collection = getattr(bundle, {"process": "prints", "printer": "printers", "filament": "filaments"}[arguments["category"]])
    edited = collection.edited_preset()
    result = {"category": arguments["category"], "edited_name": str(edited.name),
              "selected_name": str(collection.selected_preset_name()), "dirty": bool(edited.is_dirty),
              "values": {key: edited.config_value(key) for key in arguments["changes"]}}
    if arguments["category"] == "filament":
        slots = bundle.current_filament_presets()
        slot = arguments["slot_number"]
        if slot > len(slots) or slots[slot - 1] is None:
            raise ValueError("The requested native filament slot is absent or unresolved")
        result.update(slot_number=slot, slot_preset=str(slots[slot - 1].name),
                      shared_slots=[index + 1 for index, preset in enumerate(slots)
                                    if preset is not None and preset.name == edited.name])
    return result


class VelvetUniversalControl(orca.script.ScriptPluginCapabilityBase):
    win = None
    io_root = None
    busy = False
    panel_epoch = None
    running = False
    worker_loop = None
    worker_queue = None
    worker_task = None
    pending_preset = None
    preset_completion = None

    def get_name(self):
        return "VelvetOS Slicer Control"

    async def execute(self):
        if self.win is not None and self.win.is_open():
            if self.running:
                return orca.ExecutionResult.success("VelvetOS Slicer Control is already open.")
            return orca.ExecutionResult.failure(orca.PluginResult.RecoverableError,
                "Close the stopped control panel before running it again.")
        if self.worker_task is not None and not self.worker_task.done():
            return orca.ExecutionResult.failure(orca.PluginResult.RecoverableError,
                "The previous native Script invocation is still settling; do not replay its request.")
        # The normal installer places this script beneath Orca's data directory.
        # All transport files and staged exports stay beside this installed plugin,
        # within its documented implicit data-directory permissions.
        self.io_root = Path(__file__).resolve().parent / "velvet_universal_io"
        for name in ("requests", "responses", "outputs"):
            (self.io_root / name).mkdir(parents=True, exist_ok=True)
        self.panel_epoch = uuid.uuid4().hex
        self.running = True
        self.busy = False
        self.pending_preset = None
        self.preset_completion = None
        # Reuse Orca's documented per-invocation Script worker and asyncio loop.
        # UI callbacks retain the existing read/export path and enqueue plain
        # preset arguments only. No Python-created thread touches native state.
        self.worker_loop = asyncio.get_running_loop()
        self.worker_queue = asyncio.Queue(maxsize=1)
        self.worker_task = asyncio.current_task()
        self.win = orca.host.ui.create_window(title="VelvetOS Slicer Control",
            html=CONTROL_PAGE, width=440, height=250, on_message=self.on_message, on_close=self.on_close)
        self.write_hello(True)
        try:
            while self.running:
                arguments = await self.worker_queue.get()
                if arguments is None or not self.running:
                    break
                self.preset_completion = self.configure_preset_on_script_worker(arguments)
        finally:
            self.on_close()
            self.worker_loop = None
            self.worker_queue = None
            self.worker_task = None
        return orca.ExecutionResult.success("VelvetOS Slicer Control stopped.")

    def write_hello(self, running):
        _control_write(self.io_root / "hello.json", {"protocol": CONTROL_PROTOCOL,
            "pid": os.getpid(), "plugin_file": str(Path(__file__).resolve()),
            "panel_epoch": self.panel_epoch,
            "plugin_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "panel_running": running, "at": datetime.now(timezone.utc).isoformat(),
            "operations": list(CONTROL_OPERATIONS), "root": str(self.io_root)})

    def on_close(self):
        self.running = False
        if self.pending_preset is not None:
            pending = self.pending_preset
            response = {**pending["response"], "scope": "active_gui_presets", "status": "error",
                        "error": "Control stopped before current-preset readback; inspect native state before any retry.",
                        "native_action_may_have_completed": True, "selection_may_have_changed": True,
                        "at": datetime.now(timezone.utc).isoformat()}
            try:
                if not pending["path"].exists():
                    _control_write(pending["path"], response)
            except Exception:
                print("Stopped preset request remains retained without a terminal response; do not replay it.")
            self.pending_preset = None
            self.busy = False
        if self.io_root is not None:
            try:
                self.write_hello(False)
            except Exception:
                # The in-memory guard remains false even when storage failed.
                print("VelvetOS Slicer Control stopped; offline record could not be written.")
        if self.worker_loop is not None and not self.worker_loop.is_closed():
            self.worker_loop.call_soon_threadsafe(self._wake_worker)

    def _wake_worker(self):
        if self.worker_queue is not None and self.worker_queue.empty():
            self.worker_queue.put_nowait(None)

    def on_cancelled(self):
        self.on_close()

    def on_unload(self):
        # Host-forced plugin unload deliberately skips UiWindow.on_close.
        self.on_close()

    def on_message(self, message):
        if not isinstance(message, dict):
            return
        if message.get("command") == "stop":
            self.on_close()
            self.win.close()
            return
        if message.get("command") != "poll" or not self.running:
            return
        if self.pending_preset is not None:
            if self.preset_completion is not None:
                self.finish_preset_on_ui()
            return
        if self.busy:
            return
        self.busy = True
        try:
            # At most one bounded request per UI callback; no background thread
            # touches live C++ model pointers or the GL-backed project exporter.
            for path in sorted((self.io_root / "requests").glob("*.json")):
                identity = path.stem
                if len(identity) != 32 or any(char not in "0123456789abcdef" for char in identity):
                    continue
                response_path = self.io_root / "responses" / path.name
                if response_path.exists():
                    continue
                response = {"protocol": CONTROL_PROTOCOL, "request_id": identity,
                            "pid": os.getpid(), "panel_epoch": self.panel_epoch, "scope": "active_gui_project"}
                try:
                    if path.stat().st_size > 100_000:
                        raise ValueError("Live request is too large")
                    raw = path.read_bytes()
                    request = json.loads(raw)
                    if (not isinstance(request, dict) or set(request) != {"protocol", "request_id", "operation", "arguments", "panel_epoch", "expected_pid"}
                            or request["protocol"] != CONTROL_PROTOCOL or request["request_id"] != identity
                            or request["operation"] not in CONTROL_OPERATIONS or not isinstance(request["arguments"], dict)):
                        raise ValueError("Unrecognized live request contract")
                    response["request_sha256"] = hashlib.sha256(raw).hexdigest()
                    response["operation"] = request["operation"]
                    if request["expected_pid"] != os.getpid() or request["panel_epoch"] != self.panel_epoch:
                        raise ValueError("Stale request: process or control panel changed before dispatch")
                    if request["operation"] == "configure_preset":
                        _control_configure_arguments(request["arguments"])
                        before = _control_preset_snapshot(request["arguments"])
                        if self.worker_loop is None or self.worker_queue is None:
                            raise RuntimeError("The native Script worker is unavailable")
                        self.pending_preset = {"response": response, "path": response_path,
                                               "arguments": request["arguments"], "before": before}
                        try:
                            self.worker_loop.call_soon_threadsafe(self.worker_queue.put_nowait, request["arguments"])
                        except Exception:
                            self.pending_preset = None
                            raise
                        return
                    response["result"] = self.dispatch(request["operation"], request["arguments"], identity)
                    response["status"] = "verified"
                    self.win.post({"message": "Completed: " + request["operation"].replace("_", " ")})
                except Exception as error:
                    response.update(status="error", error_type=type(error).__name__, error=str(error))
                    self.win.post({"message": "Command failed: " + str(error)[:180]})
                self.record_response(response_path, response)
                break
        finally:
            if self.pending_preset is None:
                self.busy = False

    def record_response(self, response_path, response):
        response["at"] = datetime.now(timezone.utc).isoformat()
        try:
            _control_write(response_path, response)
        except Exception as error:
            terminal = {key: response[key] for key in ("protocol", "request_id", "pid", "panel_epoch",
                "request_sha256", "operation", "scope", "at") if key in response}
            terminal.update(status="error", error_type=type(error).__name__,
                error="Native operation returned, but its response could not be recorded: " + str(error)[:300],
                native_action_may_have_completed=True)
            try:
                _control_write(response_path, terminal)
            except Exception:
                self.on_close()
                self.win.post({"message": "Control stopped because the response could not be saved. Inspect the retained request before retrying."})

    def configure_preset_on_script_worker(self, arguments):
        """Only native begin_update/set/commit; no model/preset pointers retained."""
        if asyncio.current_task() is not self.worker_task:
            raise RuntimeError("Preset updates require Orca's active Script worker invocation")
        phase = "begin_update"
        try:
            editor = getattr(orca.host.preset, arguments["category"])
            transaction = (editor.begin_update(arguments["slot_number"], arguments["preset_name"])
                           if arguments["category"] == "filament" else editor.begin_update(arguments["preset_name"]))
            if not self.running:
                raise RuntimeError("Control stopped while native target selection was pending; no settings were staged")
            phase = "stage"
            for key, value in arguments["changes"].items():
                transaction.set(key, value)
            if not self.running:
                raise RuntimeError("Control stopped before commit; staged settings were not applied")
            phase = "commit"
            committed = transaction.commit()
            # PresetUpdateResult owns copied names/flags, not live host pointers.
            result = {"category": str(committed.category), "target_name": str(committed.target_name),
                      "selection_changed": bool(committed.selection_changed), "slot_number": int(committed.slot_number),
                      "slot_assignment_changed": bool(committed.slot_assignment_changed),
                      "shared_slots": [int(slot) for slot in committed.shared_slots],
                      "keys": [str(key) for key in committed.keys], "dirty": bool(committed.dirty)}
            return {"transaction": result}
        except Exception as error:
            return {"error": str(error), "error_type": type(error).__name__, "native_phase": phase,
                    "selection_may_have_changed": True}

    def finish_preset_on_ui(self):
        pending, completion = self.pending_preset, self.preset_completion
        response = pending["response"]
        response["scope"] = "active_gui_presets"
        try:
            after = _control_preset_snapshot(pending["arguments"])
            data = {"requested": pending["arguments"], "before": pending["before"], "after": after,
                    "changed_keys": [key for key in pending["arguments"]["changes"]
                                     if pending["before"]["values"].get(key) != after["values"].get(key)],
                    "unchanged_keys": [key for key in pending["arguments"]["changes"]
                                       if pending["before"]["values"].get(key) == after["values"].get(key)],
                    "same_preset_before_after": pending["before"]["edited_name"] == after["edited_name"],
                    "change_comparison_scope": "Observed edited values before target selection versus after commit; selecting another preset can itself change these values.",
                    "persistence": "Native edited preset remains unsaved; no preset file is written by this command."}
            response["result"] = data
            if "error" in completion:
                response.update(status="error", **completion)
            else:
                transaction = completion["transaction"]
                args = pending["arguments"]
                checks = {"target_matches": after["edited_name"] == transaction["target_name"],
                          "category_matches": transaction["category"] == args["category"],
                          "committed_keys_match": sorted(transaction["keys"]) == sorted(args["changes"]),
                          "values_match": all(after["values"][key] == value for key, value in args["changes"].items())}
                if args["category"] == "filament":
                    checks.update(slot_matches=transaction["slot_number"] == args["slot_number"],
                                  slot_preset_matches=after["slot_preset"] == transaction["target_name"],
                                  shared_slots_match=after["shared_slots"] == transaction["shared_slots"])
                data.update(transaction=transaction, checks=checks, native_effect_verified=all(checks.values()))
                response["status"] = "verified" if all(checks.values()) else "effect_unverified"
                if response["status"] != "verified":
                    response["error"] = "Native commit returned but independent current-preset readback did not match all requested values/bindings"
        except Exception as error:
            response.update(status="error", error_type=type(error).__name__, error=str(error),
                            native_action_may_have_completed=True)
        self.record_response(pending["path"], response)
        self.pending_preset = None
        self.preset_completion = None
        self.busy = False
        self.win.post({"message": "Preset transaction: " + response["status"]})

    def dispatch(self, operation, arguments, request_id):
        expected = {"state": set(), "presets": set(), "assembly": set(), "export_copy": set(),
                    "config": {"keys"}, "preset_config": {"collection", "name"},
                    "mesh": {"object_index", "volume_index"}}[operation]
        if set(arguments) != expected:
            raise ValueError("Unexpected or missing arguments for " + operation)
        if operation == "state":
            return {"project_path": orca.host.plater().project_path(),
                    "overview": build_overview(), "model": build_model()}
        if operation == "presets":
            return build_presets()
        if operation == "assembly":
            return build_assembly()
        if operation == "preset_config":
            return {"collection": arguments["collection"], "name": arguments["name"],
                    "rows": build_preset_config(arguments["collection"], arguments["name"])}
        if operation == "config":
            keys = arguments["keys"]
            if not isinstance(keys, list) or not 1 <= len(keys) <= 200 or any(not isinstance(k, str) for k in keys):
                raise ValueError("keys must contain 1 to 200 setting names")
            bundle = orca.host.preset_bundle()
            known = set(bundle.full_config_keys())
            if any(key not in known for key in keys):
                raise ValueError("A requested setting is absent from the actual native configuration")
            return {"values": {key: "<redacted>" if _control_private(key) else bundle.full_config_value(key) for key in keys},
                    "presets_dirty": orca.host.plater().is_presets_dirty()}
        if operation == "mesh":
            values = [arguments["object_index"], arguments["volume_index"]]
            if any(type(value) is not int or value < 0 for value in values):
                raise ValueError("Mesh indices must be nonnegative integers")
            return build_mesh(*values)
        if operation == "export_copy":
            plater = orca.host.plater()
            before = {"path": plater.project_path(), "project_dirty": plater.is_project_dirty(),
                      "presets_dirty": plater.is_presets_dirty()}
            output = self.io_root / "outputs" / (request_id + ".3mf")
            if output.exists():
                raise ValueError("Live export destination already exists")
            plater.export_3mf_copy(str(output))
            after = {"path": plater.project_path(), "project_dirty": plater.is_project_dirty(),
                     "presets_dirty": plater.is_presets_dirty()}
            if before != after or not output.is_file() or not output.stat().st_size:
                raise RuntimeError("Native copy export did not preserve observed project identity/state")
            return {"artifact": {"path": str(output), "size_bytes": output.stat().st_size,
                                 "sha256": hashlib.sha256(output.read_bytes()).hexdigest()},
                    "before": before, "after": after, "project_identity_and_dirty_state_preserved": True}
        raise ValueError("Unsupported live command")


@orca.plugin
class VelvetUniversalControlPackage(orca.base):
    def register_capabilities(self):
        orca.register_capability(VelvetUniversalControl)
