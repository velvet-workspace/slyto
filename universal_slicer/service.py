"""One capability registry over native slicers and the existing project provider.

The working state is explicitly a saved project copy. No file operation is
reported as a mutation of an unrelated open GUI, selection or undo stack.
"""
from __future__ import annotations

import copy
import configparser
import json
import math
import platform
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .discovery import discover, instances
from .geometry import inspect_3mf, instances_have_identity_linear
from .native_cli import run_native
from .native_exports import export_stl, export_settings, slice_local, statistics_capability
from .native_inspect import inspect_project_native
from .native_face import place_on_face_copy
from .native_preview import render_preview, CAMERA_VIEWS
from .native_configure import configure_project_copy, CHANGE_PROPERTIES
from .native_scoped_configure import configure_scoped_project_copy, inspect_materials, configure_filament_project_copy
from .native_paint import inspect_paint, paint_project_copy
from .model_edit import assemble_project_copy, edit_recipe_copy, _EDIT_FIELDS, VOLUME_SUBTYPES
from .native_mesh import inspect_mesh_info, transform_mesh_copy
from .profile_compat import prepare_snapmaker_cli_profile
from .profile_edit import inspect_process_profile, configure_process_profile_copy
from .prusa_profile import configure as configure_prusa_profile, CHANGES as PRUSA_CHANGES
from .installed_process import read_installed
from .windows_ui import launch_owned, snapshot_owned, close_owned, action_owned, prepare_owned_data
from .gui_verify import STATE_PROPERTIES, validate_expected, verify_saved_action
from .live_bridge import submit_live, read_live_result, configure_live, PRESET_CONFIGURATION_PROPERTIES
from .profiles import load_selected_profile, create_oem_profile
from .providers import SliceCraft, digest
from .version_cache import enrich_native_version_evidence
from .generate_matrix import assess
from .source_settings import query_settings, join_native_settings

ROOT = Path(__file__).parent
PARTIAL_ORCA = {"load_model", "load_project", "get_scene_info", "get_object_info",
                "rotate_object", "scale_object", "drop_to_bed", "get_config_values", "save_project", "export_3mf", "export_stl", "get_server_info", "list_instances"}
PHYSICAL = {"send_to_printer", "print_printer_file", "printer_control"}
PROVIDER_READ = {"project_source_details", "profiles_catalog", "profiles_defaults", "profiles_resolve", "profiles_assemble_qidi"}
GLOBAL_COMPATIBILITY = {"get_server_info", "list_instances"}


def schema(properties=None, required=()):
    return {"type": "object", "properties": properties or {}, "required": list(required), "additionalProperties": False}


STR = {"type": "string"}
TARGET = {"type": "string", "description": "Exact installation id from slicers_discover; defaults to the selected installation."}
OPS = schema({"scale": {"type": "number", "exclusiveMinimum": 0},
    "rotate_deg": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
    "arrange": {"type": "boolean"}, "orient": {"type": "boolean"},
    "repetitions": {"type": "integer", "minimum": 1, "maximum": 1000}, "ensure_on_bed": {"type": "boolean"}})
PROCESS_CHANGES = schema(copy.deepcopy(CHANGE_PROPERTIES))
PROCESS_CHANGES["minProperties"] = 1
OBJECT_CHANGES = schema({key: copy.deepcopy(value) for key, value in CHANGE_PROPERTIES.items()
    if "object" in value["x-native-scopes"]})
LAYER_CHANGES = schema({key: copy.deepcopy(value) for key, value in CHANGE_PROPERTIES.items()
    if "layer" in value["x-native-scopes"]})
LAYER_CHANGES["minProperties"] = 1
VOLUME_CHANGES = schema({key: copy.deepcopy(value) for key, value in CHANGE_PROPERTIES.items()
    if "volume" in value["x-native-scopes"]})
VOLUME_CHANGES["minProperties"] = 1
SCOPED_PART_EDIT = schema({"part_id": STR, "filament_id": {"type": "integer", "minimum": 1},
    "changes": VOLUME_CHANGES,
    "clear_settings": {"type": "array", "items": STR, "minItems": 1, "uniqueItems": True}}, ["part_id"])
SCOPED_PART_EDIT["minProperties"] = 2

VECTOR3 = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
ALLOW_NEWER_FILE = {"type": "boolean", "default": False,
    "description": "Explicit Snapmaker Orca 2.4.1 compatibility option for a 3MF rejected by its inherited CLI version gate. Uses the registered --allow-newer-file switch, leaves source bytes unchanged and still requires actual native output validation."}
HEIGHT_RANGE = schema({"min_z": {"type": "number", "minimum": 0},
    "max_z": {"type": "number", "exclusiveMinimum": 0}, "settings": LAYER_CHANGES},
    ["min_z", "max_z", "settings"])
SCOPED_OBJECT_EDIT = schema({"object_id": STR, "changes": OBJECT_CHANGES,
    "clear_settings": {"type": "array", "items": STR, "uniqueItems": True},
    "height_ranges": {"type": "array", "items": HEIGHT_RANGE},
    "filament_id": {"type": "integer", "minimum": 1},
    "parts": {"type": "array", "minItems": 1, "items": SCOPED_PART_EDIT}}, ["object_id"])
SCOPED_OBJECT_EDIT["minProperties"] = 2
ASSEMBLY_OBJECT = schema({"id": STR, "source": STR, "translation_mm": VECTOR3,
    "filament_id": {"type": "integer", "minimum": 1},
    "group_id": {"type": "integer", "minimum": 0},
    "subtype": {"enum": list(VOLUME_SUBTYPES), "description": "Non-normal volume roles currently require source-matched Bambu Studio 02.09.02.62, an STL and a multipart group with a normal printable part."},
    "settings": OBJECT_CHANGES, "height_ranges": {"type": "array", "items": HEIGHT_RANGE}}, ["source"])
ASSEMBLY_PLATE = schema({"id": STR, "name": STR,
    "objects": {"type": "array", "items": ASSEMBLY_OBJECT, "minItems": 1}}, ["objects"])
EDIT_FIELDS = {**{key: STR for key in ("plate_id", "object_id", "new_id", "name", "source")},
    "object": {**ASSEMBLY_OBJECT, "required": ["id", "source"]},
    "plate": schema({"id": STR, "name": STR,
        "objects": {"type": "array", "items": ASSEMBLY_OBJECT}}, ["id"]),
    "plate_ids": {"type": "array", "items": STR, "uniqueItems": True},
    "object_ids": {"type": "array", "items": STR, "uniqueItems": True},
    "translation_mm": VECTOR3, "delta_mm": VECTOR3,
    "subtype": {"enum": list(VOLUME_SUBTYPES)},
    "filament_id": {"type": "integer", "minimum": 1}, "group_id": {"type": "integer", "minimum": 0},
    "settings": OBJECT_CHANGES,
    "replace": {"type": "boolean"}, "height_ranges": {"type": "array", "items": HEIGHT_RANGE}}
RECIPE_EDIT = {"oneOf": [schema({"op": {"const": name},
    **{key: EDIT_FIELDS[key] for key in sorted(required | optional)}}, ["op", *sorted(required)])
    for name, (required, optional) in _EDIT_FIELDS.items()]}
LIVE_QUERY = {"oneOf": [schema({"view": {"const": view}, **properties}, ["view", *required])
    for view, properties, required in [
        ("state", {}, []), ("presets", {}, []), ("assembly", {}, []),
        ("config", {"keys": {"type": "array", "items": STR, "minItems": 1, "maxItems": 200}}, ["keys"]),
        ("preset_config", {"collection": {"enum": ["printers", "filaments", "prints"]}, "name": STR}, ["collection", "name"]),
        ("mesh", {"object_index": {"type": "integer", "minimum": 0}, "volume_index": {"type": "integer", "minimum": 0}}, ["object_index", "volume_index"]),
    ]]}

CATALOG_VIEW_FIELDS = {
    "detail": {"enum": ["full", "summary"], "default": "full",
               "description": "Summary groups equivalent capability rows; full preserves individual evidence and limitations."},
    "tool_names": {"type": "array", "items": STR, "minItems": 1, "uniqueItems": True,
                   "description": "Select exact capability names instead of returning the entire catalog."},
}


DISCOVERY_DETAIL = {"type": "string", "enum": ["full", "summary"], "default": "full",
                    "description": "Summary retains exact installation identity and manifest counts; full includes original manifest paths and metadata."}


def _installation_summary(row):
    view = dict(row)
    if "profile_manifests" in view:
        manifests = view.pop("profile_manifests")
        view["profile_manifest_count"] = len(manifests)
        view["profile_manifest_vendors"] = sorted({item["vendor"] for item in manifests if isinstance(item.get("vendor"), str)})
    return view


def _discovery_view(result, detail="full", slicer_id=None):
    if detail not in {"full", "summary"}:
        raise ValueError("Unknown discovery detail; use full or summary")
    if detail == "full" and slicer_id is None:
        return result
    rows = result["installations"]
    view = {**result, "detail": detail, "installation_count": len(rows)}
    if slicer_id is not None:
        rows = [row for row in rows if row["id"] == slicer_id]
        if len(rows) != 1:
            raise ValueError("Unknown or ambiguous installation id; use slicers_discover")
        view["selection"] = {"slicer_id": slicer_id, "matched": 1}
    view["installations"] = rows if detail == "full" else [_installation_summary(row) for row in rows]
    if detail == "summary":
        view["omitted_details"] = ["individual profile manifests"]
        view["full_detail_hint"] = "Use slicers_discover with detail=full and slicer_id for original manifest paths and counts."
    return view


def _catalog_view(result, detail="full", tool_names=None):
    """Project an existing catalog without modifying its evidence or coverage."""
    if detail not in {"full", "summary"}:
        raise ValueError("Unknown catalog detail; use full or summary")
    if detail == "full" and tool_names is None:
        return result
    upstream = result["tools"]
    additional = result["additional_capabilities"]
    if tool_names is not None:
        requested = set(tool_names)
        unknown = requested - {row["name"] for row in upstream + additional}
        if unknown:
            raise ValueError("Unknown capability names: " + ", ".join(sorted(unknown)))
        upstream = [row for row in upstream if row["name"] in requested]
        additional = [row for row in additional if row["name"] in requested]
    view = dict(result)
    view["detail"] = detail
    if tool_names is not None:
        view["selection"] = {"requested": list(tool_names), "matched": len(upstream) + len(additional),
                             "coverage_counts_scope": "entire catalog"}
    if detail == "full":
        view["tools"] = upstream
        view["additional_capabilities"] = additional
        view["additional_tools"] = [row["name"] for row in additional]
        return view

    def group(rows):
        groups = {}
        for row in rows:
            # Keep every status, scope, limitation and warning; only omit full
            # evidence paths, failed-attempt bodies and explicitly requested schemas.
            shape = {key: value for key, value in row.items()
                     if key not in {"name", "evidence", "failed_attempts", "inputSchema", "outputSchema"}}
            shape["evidence_count"] = len(row.get("evidence", []))
            if "failed_attempts" in row:
                shape["failed_attempt_count"] = len(row["failed_attempts"])
            key = json.dumps(shape, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            if key not in groups:
                groups[key] = {**shape, "names": []}
            groups[key]["names"].append(row["name"])
        return list(groups.values())

    for key in ("tools", "additional_tools", "additional_capabilities"):
        view.pop(key)
    view["upstream_groups"] = group(upstream)
    view["additional_groups"] = group(additional)
    view["omitted_details"] = ["individual evidence paths", "failed-attempt bodies"]
    view["full_detail_hint"] = "Use detail=full with tool_names for original per-tool evidence."
    return view


UNIVERSAL = [
    {"name": "slicers_discover", "description": "Discover installed slicers and exact versions. Use detail=summary for routine discovery; detail=full with slicer_id retrieves original profile manifests for one installation. Discovery is not execution proof.", "inputSchema": schema({"detail": DISCOVERY_DETAIL, "slicer_id": {"type": "string", "description": "Optional exact installation id from discovery; omit to list all installations."}})},
    {"name": "slicer_select", "description": "Select an exact installation for this MCP session. Use detail=summary to omit individual manifest listings; full preserves them. Never changes another application's GUI.", "inputSchema": schema({"slicer_id": STR, "detail": DISCOVERY_DETAIL}, ["slicer_id"])},
    {"name": "slicer_profile_select", "description": "Select an existing canonical Fabrication profile wrapper for this exact target/session. Reads original profiles and passes them to native CLI; does not edit installed settings or control a printer.", "inputSchema": schema({"slicer_id": TARGET, "profile": STR}, ["profile"])},
    {"name": "slicer_profile_from_oem", "description": "Use the existing SliceCraft resolver for an explicitly chosen installed machine and its declared defaults or explicit process/filament choices; save a task-owned flattened profile copy and select it for local native operations.", "inputSchema": schema({"slicer_id": TARGET, "manifest": STR, "machine": STR, "process": STR, "filaments": {"type": "array", "items": STR, "minItems": 1}}, ["manifest", "machine"])},
    {"name": "installed_process_profile_read", "description": "Read original installed system Process preset values for a qualified exact slicer/version, with file provenance. Omit profile for distinct key samples; use an exact returned preset selector for individual values. Not live effective state.", "inputSchema": schema({"slicer_id": TARGET, "profile": STR}, ["slicer_id"])},
    {"name": "prusa_profile_configure_copy", "description": "Change explicit typed Prusa 2.9.7 and 2.9.8 settings in an isolated native INI copy; verify saved readback and unrelated settings. Source and output inside workspace.", "inputSchema": schema({"source": STR, "output": STR, "slicer_id": TARGET, "changes": PRUSA_CHANGES}, ["source", "output", "changes"])},
    {"name": "profile_process_inspect", "description": "Inspect the selected resolved process profile through the original slicer's native settings exporter using an explicit probe model. Return existing editable keys, original/effective values and keys that this exact engine does not recognize. Requires a selected profile or an explicit wrapper. Key eligibility is not a claim that every possible edit has been tested.", "inputSchema": schema({"source": STR, "slicer_id": TARGET, "profile": STR}, ["source"])},
    {"name": "profile_process_configure_copy", "description": "Create and select a new process-profile wrapper with explicit changes to existing native process keys. Reuse the current profile loader, typed setting normalization and the original engine's settings exporter. Verify requested values, unchanged other eligible process settings and unchanged source files. Supports the actual eligible keys returned by profile_process_inspect; installed profiles and open projects remain untouched.", "inputSchema": schema({"source": STR, "slicer_id": TARGET, "profile": STR,
        "changes": {"type": "object", "minProperties": 1, "additionalProperties": {"type": ["string", "number", "boolean", "array"], "items": {"type": ["string", "number", "boolean"]}}}}, ["source", "changes"])},
    {"name": "slicer_capabilities", "description": "Inspect slicer capabilities and exact-version evidence. For routine inventory use detail=summary; for evidence use tool_names to select exact tools. For an exact selected installation, settings_catalog searches paginated source-declared keys, types and literal metadata; this is not native execution proof. Full catalog remains available (default for legacy callers).", "inputSchema": schema({"slicer_id": TARGET, "include_schemas": {"type": "boolean", "default": False}, "settings_catalog": schema({"query": {"type": "string", "maxLength": 120}, "keys": {"type": "array", "items": {"type": "string", "maxLength": 120}, "minItems": 1, "maxItems": 100, "uniqueItems": True}, "offset": {"type": "integer", "minimum": 0, "default": 0}, "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50}}), **CATALOG_VIEW_FIELDS})},
    {"name": "slicer_instances", "description": "Read actual native application processes. An observed process is not proof of its active project or unsaved state.", "inputSchema": schema()},
    {"name": "slicer_gui_prepare", "description": "Create a fresh isolated GUI data directory from an explicit exact-version seed of prepared configuration and original OEM profile files. Verify source and copied hashes; let the original application resolve its own presets. Does not copy user accounts or install plugins. Returns the data_directory for slicer_gui_launch.", "inputSchema": schema({"slicer_id": TARGET, "seed": STR}, ["seed"])},
    {"name": "slicer_gui_launch", "description": "Launch an original priority slicer in a prepared task-owned Windows data directory with optional task-owned input. Reuse the existing LIMITED interactive one-shot route, require an idle desktop and bind the new process by executable/PID/start time/session/datadir. Never attaches to another open project. Returns an owned binding and observed UI; launch does not prove loaded model state.", "inputSchema": schema({"slicer_id": TARGET, "data_directory": STR, "source": STR, "screenshot": {"type": "boolean", "default": False}, "diagnostic_webview_accessibility": {"type": "boolean", "default": False, "description": "Optional Orca2.5.2-only fresh-process WebView2 accessibility diagnostic. Uses a process-local browser flag, without changing machine/user environment or the installed binary. Browser diagnostic flags are not a permanent compatibility guarantee."}}, ["data_directory"])},
    {"name": "slicer_gui_snapshot", "description": "Read a bounded UIA tree and optional screenshot of an exact previously owned slicer instance. Uses its retained binding; no arbitrary PID or other desktop window is accepted. UI observations are distinct from project-model state.", "inputSchema": schema({"slicer_id": TARGET, "binding": STR, "screenshot": {"type": "boolean", "default": False}, "max_nodes": {"type": "integer", "minimum": 1, "maximum": 500}, "max_depth": {"type": "integer", "minimum": 1, "maximum": 12}})},
    {"name": "slicer_gui_close", "description": "Request normal close of the exact task-owned slicer instance. Never force terminates an application and never closes an unrelated user instance. Unsaved-state dialogs can leave it open and are reported. Explicit Orca fixture cleanup may decline saving only the observed owned fixture prompt, with an exact unchanged launch input and isolated task data directory. It never toggles the preference checkbox and reports the task-only save preference before and after.", "inputSchema": schema({"slicer_id": TARGET, "binding": STR,
        "discard_owned_fixture": {"type": "boolean", "default": False, "description": "Orca2.5.2 only: explicitly allow normal discard of the task-owned original fixture at its observed Save prompt. Requires fixture. Any task-only save preference effect is reported; original application settings are not edited."},
        "fixture": {"type": "string", "description": "Only with discard_owned_fixture=true: the exact unchanged task-owned source recorded in this GUI binding's launch input."}})},
    {"name": "slicer_gui_action", "description": "Dispatch a bounded native GUI action to an exact task-owned priority slicer instance, using observed controls and source-matched shortcuts. Select, clone, delete, undo, redo, save a new 3MF or open Orca's official Plugins dialog. Fixed edit-and-save actions share one bounded interaction. A key press alone does not establish success: optional expected_state checks the exact GUI-saved artifact's geometry/counts before returning verified. Other actions return dispatched with explicit limitations.", "inputSchema": schema({"slicer_id": TARGET, "binding": STR,
        "action": {"enum": ["select_all", "clone_selected", "delete_selected", "undo", "redo", "save_as", "clone_all_save_copy", "undo_save_copy", "redo_save_copy", "plugins_dialog", "snap_setup_step"]},
        "setup_step": {"enum": ["get_started", "region_next", "skip_telemetry", "printer_next", "filament_finish"], "description": "Only for snap_setup_step: an observed native setup page, without granting privacy consent or changing installation files. printer_next preserves the observed checked U1 card; filament_finish selects the explicitly prepared Snapmaker PLA Basic material through its observed checkbox before Finish."},
        "count": {"type": "integer", "minimum": 1, "maximum": 1000, "description": "Required only for clone_selected or clone_all_save_copy."},
        "output": {"type": "string", "description": "Required only for save_as or a fixed edit-and-save action; a new .3mf path inside the task workspace."},
        "resume_ui_receipt": {"type": "string", "description": "Only for clone_all_save_copy: complete the same still-open native clone-count dialog from a retained interrupted UI receipt. Binding, count, output and unchanged native baseline must match; the clone shortcut is not repeated."},
        "screenshot": {"type": "boolean", "default": False},
        "expected_state": {**schema(copy.deepcopy(STATE_PROPERTIES)), "minProperties": 1,
            "description": "Optional explicit geometry/count postconditions for save_as or a supported edit-and-save action. Success requires independent readback of the exact new 3MF."}}, ["action"])},
    {"name": "project_live_inspect", "description": "Read actual live OrcaSlicer state through its officially supported Python host API and reused official inspector builders: scene/model, presets, configuration, mesh or assembly. Requires original Orca2.5.2, an owned GUI binding and normal installation/activation/Run of the supplied plugin. Bambu/Snapmaker do not expose this plugin API. A pending request can be resumed through project_live_result.", "inputSchema": schema({"slicer_id": TARGET, "binding": STR, "query": LIVE_QUERY}, ["query"])},
    {"name": "project_live_configure", "description": "Set live process, printer or filament preset values through original OrcaSlicer 2.5.2's official native preset transaction API. Requires the normally installed and running task plugin. Native validation and unsaved-edit prompts remain in force; the official Script worker commits the batch, then the UI callback reads the actual selected preset and values. Filament changes affect all slots sharing that preset. Values use Orca's serialized strings. A pending request must be resumed with project_live_result, without resubmitting the edit.", "inputSchema": schema({"slicer_id": TARGET, "binding": STR, **copy.deepcopy(PRESET_CONFIGURATION_PROPERTIES)}, ["category", "changes"])},
    {"name": "project_live_export_copy", "description": "Ask the supported native Orca plugin to save the current GUI project, including unsaved edits, to a new task-owned 3MF. Verify native export identity/hash, saved geometry, and unchanged original GUI filename/dirty flags. Requires a normally installed/running plugin and an owned Orca2.5.2 GUI instance. Does not overwrite an existing file.", "inputSchema": schema({"slicer_id": TARGET, "binding": STR, "output": STR}, ["output"])},
    {"name": "project_live_result", "description": "Read the result of an already submitted live request using its retained request_receipt. Resumes observation without submitting or repeating a native action.", "inputSchema": schema({"slicer_id": TARGET, "request_receipt": STR}, ["request_receipt"])},
    {"name": "project_inspect", "description": "Read saved 3MF geometry including production-extension components, build transforms and dimensions. Reuse SliceCraft project inspection when available. Does not read unsaved GUI state.", "inputSchema": schema({"source": STR}, ["source"])},
    {"name": "project_inspect_native", "description": "Read mesh bounds and optional paint summary through the selected original slicer's native inspection actions, retaining saved-project settings and verifying coordinates against the file. Currently proven on stock OrcaSlicer; discover exact-version receipts for other targets.", "inputSchema": schema({"source": STR, "slicer_id": TARGET, "include_paint": {"type": "boolean", "default": False}}, ["source"])},
    {"name": "project_place_on_face_copy", "description": "Use original OrcaSlicer 2.5.2 to place one saved object/instance on its largest native convex-hull face, the face closest to an explicit normal, or a native-reported face center. Save a fresh 3MF and verify the chosen face normal, bed contact and original-engine reopen. Normal/point vectors use the object coordinates reported by project_inspect_native. Point mode requires a reported face center. Uses saved settings, not the session profile; no active GUI mutation.", "inputSchema": schema({"source": STR, "output": STR, "slicer_id": TARGET,
        "mode": {"enum": ["largest", "normal", "point"], "default": "largest"}, "vector": VECTOR3}, ["source", "output"])},
    {"name": "project_render_preview", "description": "Render one saved plate through original Bambu Studio 02.09.02.62 into a fresh 512 by 512 PNG using its native camera views. Decode the actual output pixels and verify the source remains unchanged. Uses saved project settings. This is model preview, not active GUI screenshot or sliced toolpath preview.", "inputSchema": schema({"source": STR, "output": STR, "slicer_id": TARGET,
        "plate": {"type": "integer", "minimum": 1, "maximum": 10000, "default": 1}, "camera_view": {"type": "integer", "enum": list(CAMERA_VIEWS), "default": 0}}, ["source", "output"])},
    {"name": "mesh_inspect_native", "description": "Read an STL/OBJ using the selected original slicer. Prefer native --info mesh-local dimensions, volume and facets; Bambu's empty-console fallback uses native 3MF conversion and reports project-frame dimensions/triangles without claiming volume. Bambu requires an explicitly selected profile. Does not infer active GUI state.", "inputSchema": schema({"source": STR, "slicer_id": TARGET, "profile": STR}, ["source"])},
    {"name": "mesh_transform_copy", "description": "Use the selected original slicer to rotate and uniformly scale one STL/OBJ into a new STL copy, then reimport it with the same native engine. Verify dimensions and facet/triangle count; volume is verified when native --info provides it. Bambu reuses native 3MF/STL conversion and requires an explicit selected profile. Exact requested-dimension assertions are available for quarter-turn rotations; arbitrary-angle limitations are explicit. STL contains geometry only.", "inputSchema": schema({"source": STR, "output": STR, "slicer_id": TARGET, "profile": STR,
        "operations": schema({"scale": {"type": "number", "exclusiveMinimum": 0}, "rotate_deg": VECTOR3})}, ["source", "output", "operations"])},
    {"name": "project_open_copy", "description": "Import a model or project through the selected installed slicer, export a new working 3MF copy, reopen it in the same native slicer and verify dimensions/counts.", "inputSchema": schema({"source": STR, "slicer_id": TARGET, "profile": STR}, ["source"])},
    {"name": "project_transform_copy", "description": "Flash 1.7.26 accepts a saved project or one STL with an explicit AD5M 0.4 mm single-material profile. For STL import use scale or quarter-turn rotations only. The centered 3MF uses an orthographic preview. For STL output use mesh_transform_copy. Perform scale/rotation/layout using the actual selected stock slicer, save a new project copy and verify a native reopen. Operates on a saved project, not an existing GUI. Never overwrites files.", "inputSchema": schema({"source": STR, "output": STR, "slicer_id": TARGET, "profile": STR, "operations": OPS,
        "expected_dimensions_mm": {"type": "array", "items": {"type": "number", "exclusiveMinimum": 0}, "minItems": 3, "maxItems": 3}}, ["source", "output", "operations"])},
    {"name": "project_assemble_copy", "description": "Create a new native project from explicit STL/OBJ sources using the selected original slicer's assembly-list interface. Supports named plates, per-part placement, copies through repeated mesh sources, multipart groups, filament slots, object process settings and height ranges. Save a new 3MF, reopen it in the same slicer and verify every requested effect. Retain a bound recipe for later edits. Requires an explicit resolved machine/process/filament profile; does not edit arbitrary existing 3MF or GUI state.", "inputSchema": schema({"slicer_id": TARGET, "profile": STR, "output": STR,
        "plates": {"type": "array", "items": ASSEMBLY_PLATE, "minItems": 1}}, ["output", "plates"])},
    {"name": "project_recipe_edit", "description": "Edit a project created by project_assemble_copy through its verified recipe, rebuilding a new native 3MF and reopening it for readback. Batch add/remove/clone parts, absolute or relative movement, filament assignment, object settings, height ranges, grouping, source replacement and plate creation/deletion/rename/reorder/membership. Stable recipe IDs address parts and plates. Requires the unchanged bound recipe, project and sources; default preserves the recipe's original profile. An explicit profile overrides it. Does not change an arbitrary existing project or an active GUI.", "inputSchema": schema({"recipe": STR, "output": STR, "slicer_id": TARGET, "profile": STR,
        "edits": {"type": "array", "items": RECIPE_EDIT, "minItems": 1}}, ["recipe", "output", "edits"])},
    {"name": "project_read_state", "description": "Read this MCP session's native-verified saved project copy, selected target and revision; expressly excludes active GUI state.", "inputSchema": schema()},
    {"name": "project_compare", "description": "Compare saved 3MF dimensions and object/instance counts; full paint/material equivalence is not inferred.", "inputSchema": schema({"first": STR, "second": STR}, ["first", "second"])},
    {"name": "project_export_stl", "description": "Use the original selected slicer to export a single-object 3MF as STL, reimport the STL in the same slicer and verify dimensions. STL drops colors/project settings by definition.", "inputSchema": schema({"source": STR, "output": STR, "slicer_id": TARGET, "profile": STR}, ["source", "output"])},
    {"name": "project_export_settings", "description": "Export native settings from a saved project into a new JSON (Orca family) or INI (Prusa) file; verify the actual emitted format. Optional setting_keys joins exact-version source declarations to selected native saved-project values; no effective runtime or write claim.", "inputSchema": schema({"source": STR, "output": STR, "slicer_id": TARGET, "profile": STR, "allow_newer_file": ALLOW_NEWER_FILE, "setting_keys": {"type": "array", "items": STR, "minItems": 1, "maxItems": 100, "uniqueItems": True}}, ["source", "output"])},
    {"name": "project_configure_copy", "description": "Edit typed native process settings in a new saved project: layers/walls, infill, supports, seam, brim/raft, ironing, wall generator, speeds and prime tower where supported. Verify a native reopen, unchanged measured geometry and every saved setting. Scope annotations distinguish process/object/layer options. Prusa retains only the initial five cross-family keys and its 2.9.7 CLI does not persist them in exported 3MF; failed readback is explicit.", "inputSchema": schema({"source": STR, "output": STR, "slicer_id": TARGET, "changes": PROCESS_CHANGES}, ["source", "output", "changes"])},
    {"name": "project_materials_inspect", "description": "Inspect saved 3MF filament slots, object/part IDs and assignments, plate membership, raw paint attribute face counts and the actual saved flushing-matrix blocks, multiplier and nozzle-diameter vector. Includes raw saved material/routing vectors, presence, cardinality, provenance and filament sequence without expanding native defaults or claiming effective nozzle mapping. Reads archive metadata, not live GUI or printer state; raw paint counts are not decoded filament assignments. Opt in to saved variant setting observations with Bambu 02.09.02.65 source-reference candidates, not effective values or version qualification.", "inputSchema": schema({"source": STR, "include_variant_settings": {"type": "boolean", "default": False}}, ["source"])},
    {"name": "project_paint_inspect", "description": "Read exact saved mesh resource identity, mesh SHA256, painted parent faces, decoded leaf state counts and optional paginated local triangle coordinates. Source-specific face indices, not live object IDs; no subdivision geometry or physical slot mapping assumed.", "inputSchema": schema({"source": STR, "model_part": STR, "mesh_object_id": STR, "face_start": {"type": "integer", "minimum": 0}, "face_limit": {"type": "integer", "minimum": 1, "maximum": 1000}}, ["source"])},
    {"name": "project_paint_copy", "description": "Set or clear whole saved triangle annotations for color, support or seam in a new native 3MF copy. Use project_paint_inspect for exact source SHA256, mesh identity, mesh SHA256 and zero-based face indices. Color state 1..existing slot count, support/seam 1=enforce 2=block, 0=clear. Use exactly one of state (replaces subdivisions) or remap_states (simultaneous leaf-state remap preserving existing split topology and order). Native reopen verifies mesh order and all paint codes. Not live GUI brushing or printing.", "inputSchema": schema({"source": STR, "output": STR, "slicer_id": TARGET, "source_sha256": STR, "edits": {"type": "array", "minItems": 1, "items": schema({"model_part": STR, "mesh_object_id": STR, "mesh_sha256": STR, "channel": {"type": "string", "enum": ["color", "support", "seam"]}, "face_indices": {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "integer", "minimum": 0}}, "state": {"type": "integer", "minimum": 0, "maximum": 32}, "remap_states": {"type":"object", "minProperties":1, "maxProperties":33, "propertyNames":{"pattern":"^(?:[0-9]|[12][0-9]|3[012])$"}, "additionalProperties":{"type":"integer","minimum":0,"maximum":32}}}, ["model_part", "mesh_object_id", "mesh_sha256", "channel", "face_indices"])}}, ["source", "output", "source_sha256", "edits"])},
    {"name": "project_filament_configure_copy", "description": "Edit existing solid palette slot colours and explicit saved flushing-matrix entries in a new native 3MF copy; use project_materials_inspect for actual slot and matrix IDs. No automatic purge recalculation, physical operation or live GUI editing. Native reopen verifies requested values, material metadata, geometry and source integrity.", "inputSchema": schema({"source": STR, "output": STR, "slicer_id": TARGET, "colour_edits": {"type": "array", "items": schema({"filament_id": {"type": "integer", "minimum": 1}, "colour": {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"}}, ["filament_id", "colour"])}, "flush_edits": {"type": "array", "items": schema({"matrix_index": {"type": "integer", "minimum": 1}, "from_slot": {"type": "integer", "minimum": 1}, "to_slot": {"type": "integer", "minimum": 1}, "volume_mm3": {"type": "number", "minimum": 0}}, ["matrix_index", "from_slot", "to_slot", "volume_mm3"])}}, ["source", "output"])},
    {"name": "project_scoped_configure_copy", "description": "Edit object-scoped settings and per-object layer-height ranges in a new saved 3MF copy. Address objects by the exact native object_id returned by project_inspect. Supports registered object and layer settings, explicit clearing of object overrides, replacing/clearing height ranges, assignment of existing filament slots to objects or normal parts, and setting/clearing registered volume-region overrides on normal parts and, on the three validated exact versions, modifiers via source-preserving copies with native no-op controls (modifier requests cannot combine object, height-range or filament edits). Use project_materials_inspect for exact IDs and slots. Reopens the exact output in the selected original Orca-family slicer and verifies geometry, plate layout, requested overrides, all direct object/part metadata and unaffected height ranges. Compares project_settings.config and filament_sequence.json; if the native engine normalizes project-wide settings (for example, for a foreign-version source), returns an explicit structured diff and warning. Does not edit a live GUI project.", "inputSchema": schema({"source": STR, "output": STR, "slicer_id": TARGET, "objects": {"type": "array", "items": SCOPED_OBJECT_EDIT, "minItems": 1}}, ["source", "output", "objects"])},
    {"name": "slice_local", "description": "Generate local G-code with the selected original slicer and an explicit canonical Fabrication profile, reusing the existing G-code builder/validator. No upload or physical printing. Defaults to plan_only=true. Optional statistics preserve native JSON for OrcaSlicer 2.5.2 and 2.5.5; version-pinned normalized material estimates are available for Bambu Studio 02.09.02.65 (requires plate_index) and Snapmaker Orca 2.4.2 (one unambiguous G-code output). Optional plate_index selects one 1-based plate in a saved 3MF for Bambu Studio 02.09.02.65 or OrcaSlicer 2.5.2 where native object-instance labels prove plate identity.", "inputSchema": schema({"source": STR, "output": STR, "slicer_id": TARGET, "profile": STR, "allow_newer_file": ALLOW_NEWER_FILE, "local_profile_mode": {"enum": ["orca_u1_04", "ecc2_prime_in_bounds"], "description": "Opt in for local STL only. Orca 2.5.5 U1 0.4 uses installed Orca start/end/toolchange templates. Elegoo 1.5.3.5 ECC2 moves the prime line from Y -1.2 to +1.2 mm. For local validation only, never a physical print authorization."}, "plan_only": {"type": "boolean", "default": True}, "include_statistics": {"type": "boolean", "default": False}, "plate_index": {"type": "integer", "minimum": 1}}, ["source", "output", "profile"])},
    {"name": "tool_registry", "description": "Inspect canonical tool catalog and reuse provenance. Use detail=summary for inventory; tool_names selects exact capability rows. Full detail retains crosswalk and evidence. Request include_official_commands or official_group only for pinned upstream command mappings, not installed execution proof.", "inputSchema": schema({"include_schemas": {"type": "boolean", "default": False}, "include_official_commands": {"type": "boolean", "default": False}, "official_group": STR, **CATALOG_VIEW_FIELDS})},
]


class Service:
    def __init__(self, workspace: str, slicecraft: str | None = None, roots: list[str] | None = None, evidence_roots: list[str] | None = None):
        self.workspace = Path(workspace).expanduser().resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.provider = SliceCraft(slicecraft)
        self.roots = roots or []
        self.inventory = None
        self._reset_session()
        self.implementation = {"version": __version__, "python": platform.python_version(),
            "platform": platform.platform(), "modules": {p.name: digest(p) for p in sorted(ROOT.glob("*.py"))},
            "upstream_catalog_sha256": digest(ROOT / "upstream/orcamcp_tools.json")}
        self.lock = threading.RLock()
        manifest = json.loads((ROOT / "upstream/orcamcp_tools.json").read_text(encoding="utf-8"))
        self.upstream = manifest.get("server_tools", []) + manifest.get("bridge_tools", [])
        if len(self.upstream) != 117 or len({t["name"] for t in self.upstream}) != 117:
            raise ValueError("Upstream registry drift: review extraction before deployment")
        self.receipts = []
        self.receipts_dir = self.workspace / "mcp-receipts"
        self.receipts_dir.mkdir(exist_ok=True)
        self.evidence_roots = [Path(x).expanduser().resolve() for x in (evidence_roots or [])]
        self.refresh_receipts()

    def _reset_session(self):
        self.selected = None
        self.current = None
        self.profiles = {}
        self.gui_sessions = {}
        self.revision = 0
        self.session_id = uuid.uuid4().hex

    def new_session(self):
        """Isolate the client's selections but retain the workspace, lock and evidence."""
        session = object.__new__(type(self))
        # Share only workspace-level resources, read-only metadata and device adapters.
        for name in ("workspace", "lock", "provider", "implementation", "upstream",
                     "receipts", "receipts_dir"):
            setattr(session, name, getattr(self, name))
        if hasattr(self, "experimental"):
            session.experimental = self.experimental
        session.roots = list(self.roots)
        session.evidence_roots = list(self.evidence_roots)
        session.inventory = copy.deepcopy(self.inventory)
        session.receipt_issues = dict(self.receipt_issues)
        session._reset_session()
        return session

    def refresh_receipts(self):
        """Read authorized local receipt stores only; never rewrite historical receipts."""
        found = {}
        self.receipt_issues = {"invalid": 0, "duplicate": 0, "conflict": 0}
        conflicts = set()
        roots = list(dict.fromkeys([self.receipts_dir] + [p / "mcp-receipts" for p in self.evidence_roots]))
        for root in roots:
            for path in sorted(root.glob("*.json")):
                try:
                    row = json.loads(path.read_text(encoding="utf-8"))
                    if row.get("schema") != "velvetos.universal_slicer.receipt.v1" or not isinstance(row.get("receipt_id"), str):
                        raise ValueError("invalid receipt")
                    original = Path(row["evidence_path"]).resolve()
                    if original != path.resolve():
                        if not any(original.is_relative_to(root) for root in [self.workspace]+self.evidence_roots):
                            raise ValueError("receipt original outside authorized roots")
                        if json.loads(original.read_text(encoding="utf-8")) != row:
                            raise ValueError("receipt original mismatch")
                    rid = row["receipt_id"]
                    if rid in conflicts:
                        continue
                    if rid in found:
                        if found[rid] != row:
                            conflicts.add(rid)
                            del found[rid]
                            self.receipt_issues["conflict"] += 1
                        else:
                            self.receipt_issues["duplicate"] += 1
                    else:
                        found[rid] = row
                except (OSError, ValueError, KeyError, TypeError):
                    self.receipt_issues["invalid"] += 1
        self.receipts[:] = found.values()

    def tools(self) -> list[dict]:
        result = copy.deepcopy(UNIVERSAL)
        for source in self.upstream:
            if source["name"] in PARTIAL_ORCA:
                item = {k: source[k] for k in ("name", "description", "inputSchema")}
                item["description"] = "PARTIAL COMPATIBILITY: saved-project/native-CLI session only, not unsaved GUI state. " + item["description"]
                if source["name"] in {"rotate_object", "scale_object"}:
                    item["description"] += " Only single-object projects; uniform scale and relative rotation. Volume selection and preview are unavailable."
                if source["name"] == "load_model":
                    item["description"] += " Fresh working-project sessions only; appending another model to an existing working copy is unavailable and refused."
                if source["name"] == "drop_to_bed":
                    item["description"] += " Only whole single-instance objects; no GUI undo, volume selection or instance selection."
                if source["name"] == "get_config_values":
                    item["description"] += " Explicit keys required; native saved-project values only, without GUI dirty flags, preset grouping or tab visibility."
                result.append(item)
        if self.provider.available:
            result.extend(t for t in self.provider.tools() if t["name"] in PROVIDER_READ)
        for item in result:
            item["outputSchema"] = {"type": "object", "required": ["status"],
                "properties": {"status": {"type": "string"}, "receipt_path": {"type": "string"},
                               "method": {"type": "string"}, "limitations": {"type": "array", "items": {"type": "string"}}},
                "additionalProperties": True}
            item["annotations"] = {"readOnlyHint": item["name"] in {"slicers_discover", "slicer_capabilities", "slicer_instances", "slicer_gui_snapshot", "project_live_inspect", "profile_process_inspect", "installed_process_profile_read", "project_inspect", "project_paint_inspect", "project_materials_inspect", "project_inspect_native", "mesh_inspect_native", "project_read_state", "project_compare", "tool_registry", "get_server_info", "get_scene_info", "get_object_info", "get_config_values", "list_instances"} | PROVIDER_READ,
                                   "destructiveHint": False, "openWorldHint": False}
        if getattr(self, "experimental", None):
            from .experimental import DEFINITIONS
            result.extend(copy.deepcopy(DEFINITIONS))
        return result

    def discover(self):
        self.inventory = discover(self.provider, self.roots)
        for root in [self.workspace]+self.evidence_roots:
            enrich_native_version_evidence(self.inventory, root)
        (self.workspace / "installations.json").write_text(json.dumps(self.inventory, indent=2), encoding="utf-8")
        return self.inventory

    def target(self, identity=None):
        if self.inventory is None:
            self.discover()
        identity = identity or self.selected
        matches = [i for i in self.inventory["installations"] if i["id"] == identity]
        if len(matches) != 1:
            raise ValueError("Provide an exact installation ID in slicer_id on this call. Shared HTTP relays do not retain selections.")
        return {**matches[0], **self.profiles.get(identity, {})}

    def _new_path(self, tool):
        return self.workspace / "projects" / f"{tool}-{uuid.uuid4().hex[:12]}.3mf"

    def _load_profile(self, path, target):
        fields = load_selected_profile(path, target)
        identity = " ".join(str(target.get(key, "")) for key in ("id", "name", "path")).casefold()
        if "snapmaker" in identity and str(target.get("version")) == "2.4.1":
            prepared = prepare_snapmaker_cli_profile(target, path, self.workspace,
                selected_machine=fields["selected_profile"]["machine_name"])
            fields = prepared["selected_profile_fields"]
            fields["profile_compatibility"] = {key: value for key, value in prepared.items()
                if key != "selected_profile_fields"}
        return fields

    def _current_path(self):
        if not self.current:
            raise ValueError("No working project copy; use project_open_copy, load_model or load_project")
        if self.current["slicer_id"] != self.target()["id"]:
            raise ValueError("Working copy belongs to another selected slicer; open it explicitly for this target")
        path = Path(self.current["path"])
        if not path.is_file() or digest(path) != self.current["sha256"]:
            self.current["native_reopen_verified"] = False
            raise ValueError("Working copy changed outside this session; explicitly load_project to obtain fresh native readback")
        return path

    def _record(self, name, result, target=None, support_status="adapter"):
        if name in GLOBAL_COMPATIBILITY:
            target = None
            result.setdefault("scope", "service_or_host_metadata")
        rid = uuid.uuid4().hex
        record_path = self.receipts_dir / f"{rid}.json"
        success = result.get("status") in {"verified", "ok"}
        receipt = {"schema": "velvetos.universal_slicer.receipt.v1", "receipt_id": rid,
            "at": datetime.now(timezone.utc).isoformat(), "session_id": self.session_id,
            "tool": name, "slicer_id": target["id"] if target else "service",
            "version": target["version"] if target else __version__, "success": success,
            "support_status": "partial" if name in PARTIAL_ORCA else support_status,
            "method": result.get("method", "saved_project_readback"),
            "scope": "project_file" if name in PARTIAL_ORCA - GLOBAL_COMPATIBILITY else result.get("scope", "local_capability"),
            "limitations": result.get("limitations", []), "evidence_path": str(record_path),
            "implementation": self.implementation,
            "result": result}
        record_path.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        self.receipts.append(receipt)
        result["receipt_path"] = str(record_path)
        return result

    def _native(self, name, source, output, ops, target, expected=None, profile_override=False):
        # An unchanged round trip alone cannot prove a requested transformation.
        # For one object, uniform scaling and orthogonal rotations have exact
        # dimension postconditions, independent of the rotation centre.
        changes = any(ops.get(k) for k in ("arrange", "orient", "ensure_on_bed")) or ops.get("repetitions", 1) != 1 or ops.get("scale", 1) != 1 or any(ops.get("rotate_deg", []))
        before = inspect_3mf(source) if Path(source).suffix.lower() == ".3mf" else None
        if expected is None and before:
            simple = not any(ops.get(k) for k in ("arrange", "orient")) and ops.get("repetitions", 1) == 1
            rotation = ops.get("rotate_deg", [0, 0, 0])
            orthogonal = all(math.isclose(angle / 90, round(angle / 90), abs_tol=1e-9) for angle in rotation)
            if not changes or (simple and before["instance_count"] == 1 and orthogonal):
                expected = [v * ops.get("scale", 1) for v in before["dimensions_mm"]]
                for angle, axes in zip(rotation, ((1, 2), (0, 2), (0, 1))):
                    if round(angle / 90) % 2:
                        first, second = axes
                        expected[first], expected[second] = expected[second], expected[first]
        # A selected import profile bootstraps meshes. A saved project already
        # owns its settings; silently reapplying an old profile would discard
        # later process edits during save, rotation or another round trip.
        native_target = target
        if before is not None and not profile_override:
            native_target = {key: value for key, value in target.items()
                if key not in {"native_settings", "native_filaments", "native_config", "profile_path", "selected_profile"}}
        if ((target.get("name"), target.get("version")) == ("Flash Studio Desktop", "1.7.26")
                and Path(source).suffix.lower() == ".stl" and profile_override):
            from .flash_project import project
            result = project(native_target, source, output, ops, self.workspace, expected)
            if expected is None:
                expected = result["requested_effect_check"]["expected_dimensions_mm"]
        else:
            result = run_native(native_target, source, output, ops, self.workspace, geometry_reader=inspect_3mf)
        result["profile_source"] = "explicit_profile_override" if profile_override else "saved_project" if before is not None else "session_profile_or_native_defaults"
        result["limitations"] = ["Saved project only; active GUI selection, dirty state and undo history are not observed.",
                                  "Readback compares dimensions/counts, not complete paint/material equivalence."]
        if result.get("method") == "flash_native_mesh_and_project_roundtrip":
            result["limitations"].append("AD5M import centers one solid on the bed. Use a centered XY profile (-110 to 110 mm) for local slicing.")
        if target.get("family") == "prusa" and target.get("version") == "2.9.7":
            result["print_settings_persisted"] = False
            result["limitations"].append("PrusaSlicer 2.9.7 native --export-3mf omits print settings. This geometry copy needs an explicit process/profile for slicing; native project-settings persistence is not supported by that action.")
        if expected is not None and result.get("artifact", {}).get("geometry"):
            actual = result["artifact"]["geometry"]["dimensions_mm"]
            passed = all(math.isclose(a, b, abs_tol=0.001, rel_tol=1e-7) for a, b in zip(expected, actual))
            result["requested_effect_check"] = {"expected_dimensions_mm": expected, "actual_dimensions_mm": actual, "passed": passed}
            result["requested_effects_verified"] = passed and result.get("status") == "verified"
            if not passed:
                result["status"] = "failed"
                result["error"] = "Native output does not match the requested expected dimensions"
            elif changes and before and not (ops.get("ensure_on_bed") and not any(ops.get("rotate_deg", [])) and ops.get("scale", 1) == 1 and not ops.get("arrange") and not ops.get("orient") and ops.get("repetitions", 1) == 1) and all(math.isclose(a, b, abs_tol=.001, rel_tol=1e-7) for a, b in zip(expected, before["dimensions_mm"])):
                result["status"] = "effect_unverified"
                result["requested_effects_verified"] = False
                result["limitations"].append("Unchanged bounds cannot independently prove this requested rotation/transform.")
        elif changes and result.get("status") == "verified":
            result["status"] = "effect_unverified"
            result["limitations"].append("The native roundtrip passed, but this requested transformation has no independent effect assertion; no coverage claim is made.")
        if ops.get("ensure_on_bed") and result.get("artifact", {}).get("geometry"):
            minimum_z = result["artifact"]["geometry"]["bbox_mm"]["min"][2]
            bed_passed = math.isclose(minimum_z, 0, abs_tol=0.001)
            result["bed_placement_check"] = {"minimum_z_mm": minimum_z, "expected_z_mm": 0, "passed": bed_passed}
            if not bed_passed:
                result.update(status="failed", requested_effects_verified=False, error="Native output did not satisfy the requested placement on the bed")
        if result.get("status") == "verified" and (ops.get("arrange") or ops.get("orient") or ops.get("repetitions", 1) != 1):
            result.update(status="effect_unverified", requested_effects_verified=False)
            result["limitations"].append("Dimension assertions do not independently verify layout, automatic orientation or duplication; those options currently return an unverified artifact.")
        if result.get("status") == "verified":
            self.selected = target["id"]
            self.revision += 1
            self.current = {"path": str(output), "slicer_id": target["id"], "revision": self.revision,
                            "sha256": result["artifact"]["sha256"], "native_reopen_verified": True}
        return self._record(name, result, target)

    def catalog(self, identity=None, include_schemas=False):
        target = self.target(identity) if identity or self.selected else None
        retained = []
        if target and target.get("version", "unknown").lower() not in {"unknown", "unavailable", "unverified", "not_detected"}:
            for cached in self.receipts:
                if cached.get("slicer_id") != target["id"] or cached.get("version") != target["version"]:
                    continue
                try:
                    current = json.loads(Path(cached["evidence_path"]).read_text(encoding="utf-8"))
                    keys = ("slicer_id", "version", "tool", "receipt_id")
                    if isinstance(current.get("success"), bool) and all(current.get(k) == cached.get(k) for k in keys):
                        retained.append(current)
                except (OSError, ValueError, KeyError, TypeError):
                    continue
        tools = []
        def outcomes(name):
            rows = [r for r in retained if target and r["slicer_id"] == target["id"] and r["version"] == target["version"] and r["tool"] == name]
            evaluated = [(row, assess(row, self.workspace, source=name in PARTIAL_ORCA)[0]) for row in rows]
            positive = [row for row, assessment in evaluated if assessment and assessment.get("operation_verified")]
            failed = [row for row, assessment in evaluated if assessment and assessment.get("execution_attempted")]
            diagnostic = {"mixed_outcomes": bool(positive and failed),
                "verification_state": "verified_with_failures" if positive and failed else "verified" if positive else "executed_failed" if failed else "not_verified",
                "failed_attempts": [{"evidence_path": row["evidence_path"], **assessment["attempted_result"]}
                    for row, assessment in evaluated if assessment and assessment.get("execution_attempted")]}
            return positive, failed, diagnostic
        for tool in self.upstream:
            name = tool["name"]
            matching, failed, diagnostic = outcomes(name) if name not in GLOBAL_COMPATIBILITY else ([], [], {})
            row = {"name": name, "status": "partial" if matching else "unsupported" if name in PHYSICAL else "untested",
                "callable": name in PARTIAL_ORCA, "source": "OrcaMCP",
                "capability_scope": "service_or_host_metadata" if name in GLOBAL_COMPATIBILITY else "target_application",
                "execution_method": "native_cli_project_copy" if name in PARTIAL_ORCA else None,
                "limitations": ["Physical printer execution is not authorized or implemented."] if name in PHYSICAL else
                    ["Only saved-project compatibility is implemented; active GUI semantics are unavailable."] if name in PARTIAL_ORCA else
                    ["No proven stock-installation adapter for this tool yet."],
                "evidence": [r["evidence_path"] for r in matching]}
            row.update(diagnostic)
            if failed:
                row["limitations"].append("Retained failed native attempts exist; inspect their profile/input context before reusing this capability.")
            if include_schemas:
                row["inputSchema"] = tool["inputSchema"]
            tools.append(row)
        additional = []
        source_names = {x["name"] for x in self.upstream}
        for definition in self.tools():
            name = definition["name"]
            if name in source_names:
                continue
            matching, failed, diagnostic = outcomes(name)
            row = {"name": name, "status": "partial" if matching and failed else matching[-1]["support_status"] if matching else "untested", "callable": True,
                   "evidence": [r["evidence_path"] for r in matching],
                   "limitations": matching[-1].get("limitations", []) if matching else ["No retained exact-target execution receipt; service-wide discovery/selection is reported separately."]}
            row.update(diagnostic)
            if name == "slice_local" and target:
                row["statistics"] = statistics_capability(target)
            if failed:
                row["limitations"] = row["limitations"] + ["Retained native failures qualify the successful results; see failed_attempts."]
            if include_schemas:
                row.update(inputSchema=definition["inputSchema"], outputSchema=definition["outputSchema"])
            additional.append(row)
        return {"status": "ok", "target": target, "upstream_count": len(tools), "tools": tools,
                "full_upstream_coverage": 0, "partial_upstream_tools_executed": sum(t["status"] == "partial" for t in tools),
                "additional_tools": [t["name"] for t in additional], "additional_capabilities": additional,
                "coverage_note": "A saved project copy does not satisfy OrcaMCP's live GUI contract; partial evidence is counted separately."}

    def call(self, name, arguments):
        with self.lock:
            if name.startswith("orca_experimental_") and getattr(self, "experimental", None):
                # Journal only completed native operations, bound to the app version.
                journal = self.workspace / ("alpha-" + self.session_id) / "receipts.jsonl"
                if not journal.exists():
                    state = self.experimental.run("orca_experimental_read", {"action":"app_state"})
                    native = state.get("native", {})
                    if not native.get("ready") or not native.get("version"):
                        raise ValueError("Cannot establish experimental app version")
                    journal.parent.mkdir(exist_ok=True)
                    journal.write_text(json.dumps({"tool":"read","args":{"action":"app_state"},
                        "result":{"status":"ok","native":{"ready":True,"version":native["version"]}}})+"\n",encoding="utf-8")
                result = self.experimental.run(name, arguments)
                with journal.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({"tool":name.removeprefix("orca_experimental_"),
                        "args":arguments,"result":result})+"\n")
                return result
            return self._call(name, arguments)

    def _call(self, name, a):
        if name in PHYSICAL:
            raise PermissionError("Physical printer actions are outside this deployment and require separate owner authorization")
        if name == "slicers_discover":
            return _discovery_view({"status": "ok", **self.discover()}, a.get("detail", "full"), a.get("slicer_id"))
        if name == "slicer_select":
            detail = a.get("detail", "full")
            if detail not in {"full", "summary"}:
                raise ValueError("Unknown selection detail; use full or summary")
            target = self.target(a["slicer_id"])
            previous = self.selected
            self.selected = target["id"]
            result = {"status": "ok", "selected": target, "previous": previous, "state_scope": "saved_project_copy"}
            if detail == "summary":
                result["selected"] = _installation_summary(target)
                result["detail"] = detail
                result["omitted_details"] = ["individual profile manifests"]
                result["full_detail_hint"] = "Use slicers_discover with detail=full and slicer_id for original manifests."
            return result
        if name in {"slicer_profile_select", "slicer_profile_from_oem"}:
            target = self.target(a.get("slicer_id"))
            created = None
            if name == "slicer_profile_from_oem":
                manifest = Path(a["manifest"]).resolve()
                if not manifest.is_relative_to(Path(target["installation_root"]).resolve()):
                    raise ValueError("The OEM manifest must belong to the selected installed application")
                created = create_oem_profile(self.provider, str(manifest), a["machine"], self.workspace, process=a.get("process"), filaments=a.get("filaments"))
                profile_path = created["profile_path"]
            else:
                profile_path = a["profile"]
            self.profiles[target["id"]] = self._load_profile(profile_path, target)
            self.selected = target["id"]
            return self._record(name, {"status": "ok", "method": "existing_profile_resolver", "scope": "session_profile_selection",
                "profile": self.profiles[target["id"]]["selected_profile"], "oem_resolution": created,
                "compatibility": self.profiles[target["id"]].get("profile_compatibility")}, target, "reused")
        if name == "slicer_capabilities" and "settings_catalog" in a:
            if set(a) - {"slicer_id", "settings_catalog"}:
                raise ValueError("Use settings_catalog separately from tool capability views")
            return query_settings(self.target(a.get("slicer_id")), a["settings_catalog"],
                                  change_properties=CHANGE_PROPERTIES)
        if name in {"slicer_capabilities", "tool_registry"}:
            detail = a.get("detail", "full")
            if detail == "summary" and a.get("include_schemas"):
                raise ValueError("Use detail=full with include_schemas and optional tool_names")
            result = _catalog_view(self.catalog(a.get("slicer_id"), a.get("include_schemas", False)),
                                   detail, a.get("tool_names"))
            if name == "tool_registry":
                if detail == "full":
                    result["external_reference_crosswalk"] = json.loads(
                        (ROOT / "upstream" / "external-capability-crosswalk.json").read_text(encoding="utf-8"))
                else:
                    result["omitted_details"].append("external reference crosswalk")
                official = json.loads(
                    (ROOT / "upstream" / "official-orca-command-map.json").read_text(encoding="utf-8"))
                commands = official.pop("commands")
                official["groups"] = sorted({row["group"] for row in commands})
                if a.get("include_official_commands") or a.get("official_group"):
                    group = a.get("official_group")
                    if group is not None and group not in official["groups"]:
                        raise ValueError("Unknown official command group; use tool_registry to list groups")
                    official["commands"] = [row for row in commands if group is None or row["group"] == group]
                result["official_orca_source_review"] = official
            return result
        if name in {"slicer_gui_prepare", "slicer_gui_launch", "slicer_gui_snapshot", "slicer_gui_close", "slicer_gui_action",
                   "project_live_inspect", "project_live_configure", "project_live_export_copy", "project_live_result"}:
            target = self.target(a.get("slicer_id"))
            binding = a.get("binding") or self.gui_sessions.get(target["id"])
            if name not in {"slicer_gui_prepare", "slicer_gui_launch", "project_live_result"} and not binding:
                raise ValueError("Use an owned GUI binding returned by slicer_gui_launch")
            if name == "slicer_gui_prepare":
                result = prepare_owned_data(target, self.workspace, a["seed"])
            elif name == "slicer_gui_launch":
                result = launch_owned(target, self.workspace, a["data_directory"], a.get("source"), screenshot=a.get("screenshot", False),
                    diagnostic_webview_accessibility=a.get("diagnostic_webview_accessibility", False))
                if result.get("status") == "verified":
                    self.gui_sessions[target["id"]] = result["binding_path"]
                    self.selected = target["id"]
            elif name == "slicer_gui_snapshot":
                result = snapshot_owned(target, self.workspace, binding, screenshot=a.get("screenshot", False),
                    max_nodes=a.get("max_nodes", 300), max_depth=a.get("max_depth", 7))
            elif name == "slicer_gui_close":
                result = close_owned(target, self.workspace, binding,
                    discard_owned_fixture=a.get("discard_owned_fixture", False), fixture_path=a.get("fixture"))
                if result.get("status") == "verified" and self.gui_sessions.get(target["id"]) == binding:
                    self.gui_sessions.pop(target["id"], None)
            elif name == "slicer_gui_action":
                validate_expected(a["action"], a.get("expected_state"))
                result = action_owned(target, self.workspace, binding, a["action"], count=a.get("count"),
                    output_path=a.get("output"), screenshot=a.get("screenshot", False), setup_step=a.get("setup_step"),
                    resume_ui_receipt=a.get("resume_ui_receipt"))
                result = verify_saved_action(result, self.workspace, a.get("output"), a.get("expected_state"))
            elif name == "project_live_inspect":
                query = a["query"]
                result = submit_live(target, self.workspace, binding, query["view"],
                    {key: value for key, value in query.items() if key != "view"})
            elif name == "project_live_configure":
                result = configure_live(target, self.workspace, binding, a["category"], a["changes"],
                    preset_name=a.get("preset_name", ""), slot_number=a.get("slot_number"))
            elif name == "project_live_export_copy":
                result = submit_live(target, self.workspace, binding, "export_copy", {}, output=a["output"])
            else:
                result = read_live_result(target, self.workspace, a["request_receipt"])
            result.setdefault("method", "native_configuration_copy" if name == "slicer_gui_prepare" else "owned_windows_interactive_gui")
            result.setdefault("scope", "task_owned_configuration_copy" if name == "slicer_gui_prepare" else "owned_gui_process")
            if name.startswith("slicer_gui_") and result.get("receipt_path"):
                result["ui_receipt_path"] = result.pop("receipt_path")
                if "receipt_sha256" in result:
                    result["ui_receipt_sha256"] = result.pop("receipt_sha256")
            return self._record(name, result, target, "partial" if name == "slicer_gui_action" else "adapter")
        if name == "installed_process_profile_read":
            target = self.target(a.get("slicer_id"))
            return self._record(name, read_installed(target,a.get("profile")), target)
        if name == "prusa_profile_configure_copy":
            target = self.target(a.get("slicer_id"))
            return self._record(name, configure_prusa_profile(target, a["source"], a["output"], a["changes"], self.workspace), target)
        if name in {"profile_process_inspect", "profile_process_configure_copy"}:
            target = self.target(a.get("slicer_id"))
            if a.get("profile"):
                self.profiles[target["id"]] = self._load_profile(a["profile"], target)
                target = self.target(target["id"])
            if not target.get("profile_path"):
                raise ValueError("Select an explicit resolved profile before inspecting or editing native process settings")
            if name == "profile_process_inspect":
                result = inspect_process_profile(target, target["profile_path"], a["source"], self.workspace)
            else:
                result = configure_process_profile_copy(target, target["profile_path"], a["source"], a["changes"], self.workspace)
                if result.get("status") == "verified" and result.get("requested_effects_verified"):
                    self.profiles[target["id"]] = self._load_profile(result["profile_path"], target)
                    self.selected = target["id"]
                    result["selected_profile"] = self.profiles[target["id"]]["selected_profile"]
            return self._record(name, result, target)
        if name == "project_inspect_native":
            target = self.target(a.get("slicer_id"))
            return self._record(name, inspect_project_native(target, a["source"], self.workspace,
                include_paint=a.get("include_paint", False)), target)
        if name in {"project_place_on_face_copy", "project_render_preview"}:
            target = self.target(a.get("slicer_id"))
            if name == "project_place_on_face_copy":
                result = place_on_face_copy(target, a["source"], a["output"], self.workspace,
                    mode=a.get("mode", "largest"), vector=a.get("vector"))
                if result.get("status") == "verified" and result.get("requested_effects_verified"):
                    self.selected = target["id"]
                    self.revision += 1
                    self.current = {"path": str(a["output"]), "slicer_id": target["id"], "revision": self.revision,
                        "sha256": result["artifact"]["sha256"], "native_reopen_verified": True}
            else:
                result = render_preview(target, a["source"], a["output"], self.workspace,
                    plate=a.get("plate", 1), camera_view=a.get("camera_view", 0))
            return self._record(name, result, target)
        if name in {"mesh_inspect_native", "mesh_transform_copy"}:
            target = self.target(a.get("slicer_id"))
            if a.get("profile"):
                self.profiles[target["id"]] = self._load_profile(a["profile"], target)
                target = self.target(target["id"])
            if name == "mesh_inspect_native":
                result = inspect_mesh_info(target, a["source"], self.workspace)
            else:
                result = transform_mesh_copy(target, a["source"], a["output"], a["operations"], self.workspace)
            return self._record(name, result, target)
        if name in {"slicer_instances", "list_instances"}:
            if self.inventory is None:
                self.discover()
            result = {"status": "ok", "scope": "process_inventory", "method": "native_process_query",
                "instances": instances(self.inventory["installations"]), "gui_project_state": "not_observed"}
            return self._record(name, result, self.target() if self.selected else None)
        if name == "get_server_info":
            if a.get("section"):
                raise ValueError("Upstream OrcaMCP guide sections are not this server's runtime documentation; use tool_registry")
            return self._record(name, {"status": "ok", "name": "VelvetOS Universal Slicer MCP", "version": __version__,
                "host": platform.node(), "session_id": self.session_id, "state_scope": "saved_project_copy",
                "slicecraft": self.provider.provenance(), "orca_mcp_runtime_required": False}, self.target() if self.selected else None)
        if name in {"project_inspect", "get_object_info", "get_scene_info", "project_read_state"}:
            if a.get("include_preview") or a.get("with_model_object_features") or "preview_resolution" in a or "preview_views" in a:
                raise ValueError("GUI previews and mesh-health feature calculations are unavailable from the saved geometry reader")
            source = a["source"] if name == "project_inspect" else self._current_path()
            geometry = inspect_3mf(source)
            if name == "get_object_info":
                index = a["object_id"]
                logical = list(dict.fromkeys(o["id"] for o in geometry["objects"]))
                if not 0 <= index < len(logical):
                    raise ValueError("object_id is outside the saved project's built objects")
                members = [o for o in geometry["objects"] if o["id"] == logical[index]]
                geometry = {**members[0], "logical_object_index": index, "instances": members}
            result = {"status": "ok", "scope": "project_file", "project": self.current,
                "geometry": geometry, "active_gui_state": "not_observed"}
            if name == "project_inspect" and self.provider.available:
                result["existing_provider_inspection"] = self.provider.call("project_inspect", {"source": str(source)})
            return self._record(name, result, self.target() if self.selected else None)
        if name == "project_compare":
            first, second = inspect_3mf(a["first"]), inspect_3mf(a["second"])
            result = {"status": "ok", "scope": "project_file", "method": "existing_3mf_geometry_comparison", "first": first, "second": second,
                "dimension_delta_mm": [b - c for b, c in zip(second["dimensions_mm"], first["dimensions_mm"])],
                "same_object_count": first["object_count"] == second["object_count"],
                "same_instance_count": first["instance_count"] == second["instance_count"], "full_equivalence_claimed": False}
            return self._record(name, result, self.target() if self.selected else None)
        if name in PROVIDER_READ:
            result = {"status": "ok", "scope": "installed_profiles", "method": "reused_slicecraft_binary",
                      "provider_result": self.provider.call(name, a)}
            return self._record(name, result, self.target() if self.selected else None, "reused")
        if name == "project_transform_copy":
            target = self.target(a.get("slicer_id"))
            if a.get("profile"):
                self.profiles[target["id"]] = self._load_profile(a["profile"], target)
                target = self.target(target["id"])
            return self._native(name, a["source"], a["output"], a["operations"], target, a.get("expected_dimensions_mm"), profile_override=bool(a.get("profile")))
        if name == "project_configure_copy":
            target = self.target(a.get("slicer_id"))
            result = configure_project_copy(target, a["source"], a["output"], self.workspace, a["changes"], geometry_reader=inspect_3mf)
            if result.get("status") == "verified" and result.get("requested_effects_verified"):
                self.selected = target["id"]
                self.revision += 1
                self.current = {"path": str(a["output"]), "slicer_id": target["id"], "revision": self.revision,
                    "sha256": result["artifact"]["sha256"], "native_reopen_verified": True}
            return self._record(name, result, target)
        if name == "project_materials_inspect":
            return self._record(name, inspect_materials(a["source"], a.get("include_variant_settings", False)))
        if name == "project_paint_inspect":
            return self._record(name, inspect_paint(a["source"], a.get("model_part"), a.get("mesh_object_id"), a.get("face_start",0), a.get("face_limit",100)))
        if name == "project_paint_copy":
            target = self.target(a.get("slicer_id"))
            result = paint_project_copy(target, a["source"], a["output"], self.workspace, a["source_sha256"], a["edits"])
            if result.get("status") == "verified" and result.get("requested_effects_verified"):
                self.selected = target["id"]
                self.revision += 1
                self.current = {"path": str(a["output"]), "slicer_id": target["id"], "revision": self.revision,
                    "sha256": result["artifact"]["sha256"], "native_reopen_verified": True}
            return self._record(name, result, target)
        if name == "project_filament_configure_copy":
            target = self.target(a.get("slicer_id"))
            result = configure_filament_project_copy(target, a["source"], a["output"], self.workspace,
                                                     a.get("colour_edits"), a.get("flush_edits"))
            if result.get("status") == "verified" and result.get("requested_effects_verified"):
                self.selected = target["id"]
                self.revision += 1
                self.current = {"path": str(a["output"]), "slicer_id": target["id"], "revision": self.revision,
                    "sha256": result["artifact"]["sha256"], "native_reopen_verified": True}
            return self._record(name, result, target)
        if name == "project_scoped_configure_copy":
            target = self.target(a.get("slicer_id"))
            result = configure_scoped_project_copy(target, a["source"], a["output"], self.workspace, a["objects"])
            if result.get("status") == "verified" and result.get("requested_effects_verified"):
                self.selected = target["id"]
                self.revision += 1
                self.current = {"path": str(a["output"]), "slicer_id": target["id"], "revision": self.revision,
                    "sha256": result["artifact"]["sha256"], "native_reopen_verified": True}
            return self._record(name, result, target)
        if name in {"project_assemble_copy", "project_recipe_edit"}:
            target = self.target(a.get("slicer_id"))
            if a.get("profile"):
                self.profiles[target["id"]] = self._load_profile(a["profile"], target)
                target = self.target(target["id"])
            if name == "project_assemble_copy":
                result = assemble_project_copy(target, a["plates"], a["output"], self.workspace)
            else:
                result = edit_recipe_copy(target, a["recipe"], a["output"], self.workspace, a["edits"],
                    profile_override=bool(a.get("profile")))
            if result.get("status") == "verified" and result.get("requested_effects_verified"):
                self.selected = target["id"]
                self.revision += 1
                self.current = {"path": str(a["output"]), "slicer_id": target["id"], "revision": self.revision,
                    "sha256": result["artifact"]["sha256"], "native_reopen_verified": True,
                    "assembly_recipe": result["recipe"]}
            return self._record(name, result, target)
        if name in {"project_open_copy", "load_model", "load_project"}:
            if a.get("include_preview") or a.get("import_options") or "multipart" in a:
                raise ValueError("This stock CLI adapter cannot preserve requested GUI import options or preview semantics")
            source = a.get("source", a.get("file_path"))
            target = self.target(a.get("slicer_id"))
            if a.get("profile"):
                self.profiles[target["id"]] = self._load_profile(a["profile"], target)
                target = self.target(target["id"])
            if name == "load_model" and self.current and self.current["slicer_id"] == target["id"]:
                raise ValueError("load_model cannot append to this existing working project; use project_open_copy explicitly for a separate project")
            return self._native(name, source, self._new_path(name), {}, target, profile_override=bool(a.get("profile")))
        if name in {"project_export_stl", "project_export_settings", "slice_local", "export_stl"}:
            target = self.target(a.get("slicer_id"))
            source_page = None
            if name == "project_export_settings" and "setting_keys" in a:
                if a.get("profile") or Path(a["source"]).suffix.lower() != ".3mf":
                    raise ValueError("setting_keys requires a saved 3MF project without a profile override")
                source_page = query_settings(target, {"keys": a["setting_keys"], "limit": 100},
                                             change_properties=CHANGE_PROPERTIES)
            if a.get("profile"):
                self.profiles[target["id"]] = self._load_profile(a["profile"], target)
                target = self.target(target["id"])
            if name == "export_stl":
                if a.get("format", "stl") != "stl" or a.get("one_file_per_object") or "object_ids" in a:
                    raise ValueError("Compatibility export currently supports a whole single-object STL only")
                source, output = self._current_path(), a["output_path"]
            else:
                source, output = a["source"], a["output"]
            if name in {"export_stl", "project_export_stl"}:
                result = export_stl(target, source, output, self.workspace, geometry_reader=inspect_3mf)
            elif name == "project_export_settings":
                settings_target = target if a.get("profile") else {key: value for key, value in target.items()
                    if key not in {"native_settings", "native_filaments", "native_config", "profile_path", "selected_profile"}}
                result = export_settings(settings_target, source, output, self.workspace,
                    allow_newer_file=a.get("allow_newer_file", False))
                result["profile_source"] = "explicit_profile_override" if a.get("profile") else "saved_project"
                if source_page is not None and result.get("status") == "verified" and result.get("input_unchanged"):
                    artifact = Path(result["artifact"]["path"])
                    if digest(artifact) != result["artifact"]["sha256"]:
                        raise ValueError("Native settings artifact changed before typed readback")
                    text = artifact.read_text(encoding="utf-8-sig")
                    if target["family"] == "prusa":
                        parser = configparser.ConfigParser(interpolation=None, strict=False)
                        parser.read_string("[native_profile]\n" + text)
                        values = dict(parser["native_profile"])
                    else:
                        values = json.loads(text)
                    result["settings_readback"] = join_native_settings(source_page, values)
            else:
                helper = ROOT / "gcode_tool.py"
                result = slice_local(target, source, output, self.workspace, profile_path=target["profile_path"], gcode_tool_path=helper, plan_only=a.get("plan_only", True), include_statistics=a.get("include_statistics", False), allow_newer_file=a.get("allow_newer_file", False), **{k: a[k] for k in ("plate_index", "local_profile_mode") if k in a})
            return self._record(name, result, target)
        if name in {"save_project", "export_3mf"}:
            return self._native(name, self._current_path(), a.get("output_path") or self._new_path(name), {}, self.target())
        if name == "get_config_values":
            if a.get("dirty_only") or not a.get("keys"):
                raise ValueError("This adapter requires explicit setting keys; live selected presets and dirty flags are unavailable")
            target, source = self.target(), self._current_path()
            output = self.workspace / "settings" / (uuid.uuid4().hex + (".ini" if target["family"] == "prusa" else ".json"))
            settings_target = {key: value for key, value in target.items()
                if key not in {"native_settings", "native_filaments", "native_config", "profile_path", "selected_profile"}}
            result = export_settings(settings_target, source, output, self.workspace)
            result["profile_source"] = "saved_project"
            result["limitations"] = ["Saved-project native settings only; no GUI dirty flags, preset grouping or tab visibility."]
            if result.get("status") == "verified":
                text = output.read_text(encoding="utf-8-sig")
                if target["family"] == "prusa":
                    parser = configparser.ConfigParser(interpolation=None, strict=False)
                    parser.read_string("[native_profile]\n" + text)
                    values = dict(parser["native_profile"])
                else:
                    values = json.loads(text)
                missing = [key for key in a["keys"] if key not in values]
                if missing:
                    result.update(status="failed", error="Unknown settings in the actual native export: " + ", ".join(missing))
                else:
                    def private(key):
                        compact = key.lower().replace("_", "").replace("-", "")
                        return any(part in compact for part in ("apikey", "password", "token", "secret"))
                    result["values"] = {key: "<redacted>" if private(key) else values[key] for key in a["keys"]}
            return self._record(name, result, target)
        if name == "drop_to_bed":
            if a.get("include_preview") or "volume_id" in a or "instance_id" in a:
                raise ValueError("Drop compatibility supports a whole object only, without GUI preview or selection")
            source = self._current_path()
            before = inspect_3mf(source)
            if a["object_id"] != 0 or before["instance_count"] != 1:
                raise ValueError("Drop compatibility currently requires one built object")
            return self._native(name, source, self._new_path(name), {"ensure_on_bed": True}, self.target())
        if name in {"rotate_object", "scale_object"}:
            if a.get("include_preview") or "volume_id" in a:
                raise ValueError("Volume selection and GUI preview are unavailable in this native CLI adapter")
            source = self._current_path()
            before = inspect_3mf(source)
            if a["object_id"] != 0 or before["instance_count"] != 1:
                raise ValueError("Object compatibility tools currently require one built object; use project_transform_copy for whole-project operations")
            if name == "rotate_object":
                if a.get("relative", True) is not True:
                    raise ValueError("Only relative rotation is supported")
                if not instances_have_identity_linear(before):
                    raise ValueError("The native CLI rotates object geometry below its instance transform; plate/world-axis compatibility requires identity instance rotation/scale/mirror")
                ops = {"rotate_deg": [a.get(k, 0) for k in ("x", "y", "z")]}
            else:
                if a.get("uniform") is True and "x" in a:
                    value = a["x"]
                elif all(k in a for k in ("x", "y", "z")) and a["x"] == a["y"] == a["z"]:
                    value = a["x"]
                else:
                    raise ValueError("The native CLI adapter supports uniform scale only: pass uniform=true and x")
                # Upstream scale_object drops an object to the bed unless it
                # was already sinking. Reuse the native implementation of that
                # behavior; do not silently alter the general transform tool.
                minimum_z = before["bbox_mm"]["min"][2]
                ops = {"scale": value, "ensure_on_bed": minimum_z >= -0.001}
            return self._native(name, source, self._new_path(name), ops, self.target())
        raise ValueError("Tool is in the source catalog but has no proven stock-installation implementation: " + name)
