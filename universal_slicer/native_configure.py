"""Bounded process-setting edits in copies made by original native slicers.

The native application exports the effective saved-project settings, loads the
modified full configuration, saves/reopens a copy, and exports settings again
without an override. This module owns no profile inheritance or slicing engine.
"""
from __future__ import annotations

import configparser
import io
import json
import math
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from . import native_cli as native
from .geometry import inspect_3mf
from .source_settings import shared_bound
from .native_exports import _finish, export_settings


# Common registered fields and enum values in the exact Orca 2.5.2, Bambu
# 02.09.02.62 and Snapmaker 2.4.1 PrintConfig.cpp/PrintConfig.hpp sources.
# PrintObjectConfig applies at process/object scope; PrintRegionConfig also
# supports height-range and modifier-volume overrides. Native layer_height range handling is an
# already verified exception. adaptive_layer_height is commented out in all
# three releases and is deliberately absent. A registered field is not proof
# that an installed application persists it: every operation still reads back.
# ConfigOptionInt stores a signed C++ int on the Windows native targets.
# Count inputs are nonnegative; this is a representation limit, not a
# guarantee of practical slicing or validity for a particular setting.
_NATIVE_COUNT_MAX = 2**31 - 1
_ALL_SCOPES = ("process", "object", "layer", "volume")
_LAYER_SCOPES = ("process", "object", "layer")
_OBJECT_SCOPES = ("process", "object")
_COMMON_INFILL = ("alignedrectilinear", "zigzag", "crosszag", "lockedzag", "line", "grid",
                  "triangles", "tri-hexagon", "cubic", "adaptivecubic", "supportcubic", "lightning",
                  "honeycomb", "3dhoneycomb", "crosshatch", "gyroid", "concentric", "hilbertcurve",
                  "archimedeanchords", "octagramspiral")


# Opt in per bound. A missing bound, manual restriction, scope or alias
# must never be widened by a vendor catalog update.
NATIVE = object()


def _definition(key, kind, *, aliases=(), prusa=None, scopes=_ALL_SCOPES, minimum=None,
                maximum=None, values=()):
    if minimum is NATIVE:
        minimum = shared_bound(key, "minimum")
    if maximum is NATIVE:
        maximum = shared_bound(key, "maximum")
    return {"key": key, "aliases": (key, *aliases), "prusa_key": prusa, "kind": kind,
            "scopes": scopes, "minimum": minimum, "maximum": maximum, "values": values}


# Aliases are retained only for the five existing cross-family operations.
# The 15 additional _LAYER_SCOPES fields are common PrintRegionConfig members
# in Bambu v02.09.02.65, Orca f92a7c065c57 (2.5.2), and Snapmaker
# e8f1aa06d688 (2.4.2). Saved object and height-range reopen is verified;
# no new modifier-volume or live GUI claim. Earlier process-only notes refer
# to the original batch scope, not these explicitly promoted fields.
# The surface/seam/infill region fields also use _LAYER_SCOPES after
# original saved-project object/range reopen validation.
# The 26 newly promoted support/raft/object fields are common PrintObjectConfig
# members of the same exact three sources. Native saved-object reopen is verified;
# they do not gain height-range or modifier-volume scope.
_SETTINGS = (
    # Shared absolute-mm subset: Bambu coFloat, Orca/Snapmaker coFloatOrPercent.
    # Reject percent inputs across these three targets; deliberate 0..10 mm adapter bound.
    _definition("line_width", "number", scopes=("process",), minimum=NATIVE, maximum=10),
    _definition("initial_layer_line_width", "number", scopes=("process",), minimum=NATIVE, maximum=10),
    _definition("inner_wall_line_width", "number", scopes=("process",), minimum=NATIVE, maximum=10),
    _definition("outer_wall_line_width", "number", scopes=("process",), minimum=NATIVE, maximum=10),
    _definition("internal_solid_infill_line_width", "number", scopes=("process",), minimum=NATIVE, maximum=10),
    _definition("skeleton_infill_line_width", "number", scopes=("process",), minimum=NATIVE, maximum=10),
    _definition("skin_infill_line_width", "number", scopes=("process",), minimum=NATIVE, maximum=10),
    _definition("sparse_infill_line_width", "number", scopes=("process",), minimum=NATIVE, maximum=10),
    _definition("support_line_width", "number", scopes=("process",), minimum=NATIVE, maximum=10),
    _definition("top_surface_line_width", "number", scopes=("process",), minimum=NATIVE, maximum=10),
    _definition("top_surface_pattern", "enum", scopes=("process",), values=("concentric", "monotonic", "monotonicline", "alignedrectilinear", "hilbertcurve", "archimedeanchords", "octagramspiral")),
    _definition("layer_height", "height", prusa="layer_height", scopes=_LAYER_SCOPES),
    _definition("wall_loops", "count", aliases=("perimeters",), prusa="perimeters", minimum=NATIVE),
    _definition("sparse_infill_density", "percent", aliases=("fill_density",), prusa="fill_density", minimum=NATIVE, maximum=NATIVE),
    _definition("top_shell_layers", "count", aliases=("top_solid_layers",), prusa="top_solid_layers", minimum=NATIVE),
    _definition("bottom_shell_layers", "count", aliases=("bottom_solid_layers",), prusa="bottom_solid_layers", minimum=NATIVE),
    _definition("enable_support", "bool", scopes=_OBJECT_SCOPES),
    _definition("support_on_build_plate_only", "bool", scopes=_OBJECT_SCOPES),
    _definition("enable_prime_tower", "bool", scopes=("process",)),
    _definition("support_type", "enum", scopes=_OBJECT_SCOPES,
                values=("normal(auto)", "tree(auto)", "normal(manual)", "tree(manual)")),
    _definition("support_style", "enum", scopes=_OBJECT_SCOPES,
                values=("default", "grid", "snug", "tree_slim", "tree_strong", "tree_hybrid")),
    _definition("seam_position", "enum", scopes=_OBJECT_SCOPES,
                values=("nearest", "aligned", "back", "random")),
    _definition("sparse_infill_pattern", "enum", values=_COMMON_INFILL),
    _definition("brim_type", "enum", scopes=_OBJECT_SCOPES,
                values=("auto_brim", "brim_ears", "outer_only", "inner_only", "outer_and_inner", "no_brim")),
    _definition("ironing_type", "enum", values=("no ironing", "top", "topmost", "solid")),
    _definition("wall_generator", "enum", scopes=_OBJECT_SCOPES, values=("classic", "arachne")),
    _definition("support_top_z_distance", "number", scopes=_OBJECT_SCOPES, minimum=0),
    _definition("support_bottom_z_distance", "number", scopes=_OBJECT_SCOPES, minimum=0),
    _definition("brim_width", "number", scopes=_OBJECT_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("brim_object_gap", "number", scopes=_OBJECT_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("ironing_spacing", "number", minimum=NATIVE, maximum=NATIVE),
    _definition("ironing_flow", "percent", minimum=NATIVE, maximum=NATIVE),
    _definition("support_threshold_angle", "count", scopes=_OBJECT_SCOPES, minimum=1, maximum=NATIVE),
    _definition("raft_layers", "count", scopes=_OBJECT_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("outer_wall_speed", "speed_vector", minimum=1),
    _definition("inner_wall_speed", "speed_vector", minimum=1),
    _definition("sparse_infill_speed", "speed_vector", minimum=1),
    # Shared enum intersections and bounded Arachne percentages; saved process only.
    _definition("ironing_pattern", "enum", scopes=_LAYER_SCOPES, values=('concentric',)),
    _definition("support_ironing_pattern", "enum", scopes=("process",), values=('concentric',)),
    _definition("seam_slope_type", "enum", scopes=_LAYER_SCOPES, values=('none', 'external', 'all')),
    _definition("support_base_pattern", "enum", scopes=("process",), values=('default', 'rectilinear', 'rectilinear-grid', 'honeycomb', 'lightning', 'hollow')),
    _definition("support_interface_pattern", "enum", scopes=("process",), values=('auto', 'rectilinear', 'concentric', 'rectilinear_interlaced', 'grid')),
    _definition("wall_sequence", "enum", scopes=_LAYER_SCOPES, values=('inner wall/outer wall', 'outer wall/inner wall', 'inner-outer-inner wall')),
    _definition("min_bead_width", "percent", scopes=("process",), minimum=NATIVE, maximum=100),
    _definition("min_feature_size", "percent", scopes=("process",), minimum=NATIVE, maximum=100),
    _definition("wall_transition_filter_deviation", "percent", scopes=("process",), minimum=NATIVE, maximum=100),
    _definition("wall_transition_length", "percent", scopes=("process",), minimum=NATIVE, maximum=100),
    _definition("slice_closing_radius", "number", scopes=("process",), minimum=NATIVE),
    _definition("enable_tower_interface_features", "bool", scopes=("process",)),
    # Common literal registrations in the exact Orca 2.5.2, Bambu .65
    # and Snapmaker Orca 2.4.2 source catalog. Only process-level writes
    # are admitted here; no claim of scoped override or toolpath effects.
    _definition("top_surface_speed", "speed_vector", scopes=("process",), minimum=1),
    _definition("internal_solid_infill_speed", "speed_vector", scopes=("process",), minimum=1),
    _definition("gap_infill_speed", "speed_vector", scopes=("process",), minimum=1),
    _definition("travel_speed", "speed_vector", scopes=("process",), minimum=NATIVE),
    _definition("initial_layer_speed", "speed_vector", scopes=("process",), minimum=1),
    _definition("initial_layer_infill_speed", "speed_vector", scopes=("process",), minimum=NATIVE),
    _definition("bridge_speed", "speed_vector", scopes=("process",), minimum=1),
    _definition("top_shell_thickness", "number", scopes=_LAYER_SCOPES, minimum=NATIVE),
    _definition("bottom_shell_thickness", "number", scopes=_LAYER_SCOPES, minimum=NATIVE),
    _definition("infill_wall_overlap", "percent", scopes=_LAYER_SCOPES, minimum=0, maximum=100),
    _definition("bridge_flow", "number", scopes=_LAYER_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("detect_thin_wall", "bool", scopes=_LAYER_SCOPES),
    _definition("detect_overhang_wall", "bool", scopes=_LAYER_SCOPES),
    _definition("reduce_crossing_wall", "bool", scopes=("process",)),
    _definition("support_interface_top_layers", "count", scopes=_OBJECT_SCOPES, minimum=NATIVE),
    _definition("support_object_xy_distance", "number", scopes=_OBJECT_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("skirt_loops", "count", scopes=("process",), minimum=NATIVE, maximum=NATIVE),
    _definition("skirt_distance", "number", scopes=("process",), minimum=NATIVE, maximum=55),
    # Exact common source registrations; process copies only. Native persistence is verified per call.
    _definition("alternate_extra_wall", "bool", scopes=_LAYER_SCOPES),
    _definition("only_one_wall_first_layer", "bool", scopes=("process",)),
    _definition("bridge_angle", "number", scopes=_LAYER_SCOPES, minimum=NATIVE, maximum=180),
    _definition("infill_direction", "number", scopes=_LAYER_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("top_surface_density", "percent", scopes=_LAYER_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("bottom_surface_density", "percent", scopes=_LAYER_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("support_interface_spacing", "number", scopes=_OBJECT_SCOPES, minimum=NATIVE),
    _definition("support_base_pattern_spacing", "number", scopes=_OBJECT_SCOPES, minimum=NATIVE),
    _definition("support_angle", "number", scopes=_OBJECT_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("minimum_sparse_infill_area", "number", scopes=_LAYER_SCOPES, minimum=NATIVE),
    _definition("elefant_foot_compensation", "number", scopes=("process",), minimum=NATIVE),
    _definition("support_speed", "speed_vector", scopes=("process",), minimum=1),
    _definition("support_interface_speed", "speed_vector", scopes=("process",), minimum=NATIVE),
    # Common exact-version source registrations; saved process copies only.
    _definition("bridge_no_support", "bool", scopes=_OBJECT_SCOPES),
    _definition("detect_narrow_internal_solid_infill", "bool", scopes=_OBJECT_SCOPES),
    _definition("enforce_support_layers", "count", scopes=_OBJECT_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("infill_combination", "bool", scopes=_LAYER_SCOPES),
    _definition("infill_lock_depth", "number", scopes=_LAYER_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("infill_shift_step", "number", scopes=_LAYER_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("ironing_inset", "number", scopes=_LAYER_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("is_infill_first", "bool", scopes=("process",)),
    _definition("max_bridge_length", "number", scopes=_OBJECT_SCOPES, minimum=NATIVE),
    _definition("seam_slope_min_length", "number", scopes=_LAYER_SCOPES, minimum=NATIVE),
    _definition("seam_slope_steps", "count", scopes=_LAYER_SCOPES, minimum=NATIVE),
    _definition("skeleton_infill_density", "percent", scopes=_LAYER_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("skin_infill_density", "percent", scopes=_LAYER_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("skin_infill_depth", "number", scopes=_LAYER_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("support_bottom_interface_spacing", "number", scopes=_OBJECT_SCOPES, minimum=NATIVE),
    _definition("support_object_first_layer_gap", "number", scopes=_OBJECT_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("support_remove_small_overhang", "bool", scopes=_OBJECT_SCOPES),
    _definition("thick_bridges", "bool", scopes=_OBJECT_SCOPES),
    _definition("tree_support_branch_angle", "number", scopes=("process",), minimum=NATIVE, maximum=NATIVE),
    _definition("tree_support_branch_diameter", "number", scopes=("process",), minimum=NATIVE, maximum=NATIVE),
    _definition("tree_support_branch_diameter_angle", "number", scopes=("process",), minimum=NATIVE, maximum=NATIVE),
    _definition("tree_support_branch_distance", "number", scopes=("process",), minimum=NATIVE, maximum=NATIVE),
    _definition("wall_distribution_count", "count", scopes=("process",), minimum=NATIVE),
    _definition("wall_transition_angle", "number", scopes=("process",), minimum=NATIVE, maximum=NATIVE),
    # Common exact-version source registrations; saved process copies only.
    _definition("filter_out_gap_fill", "number", scopes=_LAYER_SCOPES),
    _definition("fuzzy_skin_first_layer", "bool", scopes=_LAYER_SCOPES),
    _definition("fuzzy_skin_octaves", "count", scopes=_LAYER_SCOPES, minimum=NATIVE, maximum=NATIVE),
    _definition("independent_support_layer_height", "bool", scopes=_OBJECT_SCOPES),
    _definition("interface_shells", "bool", scopes=_OBJECT_SCOPES),
    _definition("precise_outer_wall", "bool", scopes=_LAYER_SCOPES),
    _definition("precise_z_height", "bool", scopes=_OBJECT_SCOPES),
    _definition("scarf_angle_threshold", "count", scopes=("process",), minimum=NATIVE, maximum=NATIVE),
    _definition("seam_slope_conditional", "bool", scopes=_LAYER_SCOPES),
    _definition("seam_slope_entire_loop", "bool", scopes=_LAYER_SCOPES),
    _definition("seam_slope_inner_walls", "bool", scopes=_LAYER_SCOPES),
    _definition("support_critical_regions_only", "bool", scopes=_OBJECT_SCOPES),
    _definition("support_expansion", "number", scopes=_OBJECT_SCOPES),
    _definition("support_interface_loop_pattern", "bool", scopes=_OBJECT_SCOPES),
    _definition("support_interface_not_for_body", "bool", scopes=_OBJECT_SCOPES),
    _definition("support_ironing_flow", "percent", scopes=("process",), minimum=NATIVE, maximum=NATIVE),
    _definition("support_ironing_spacing", "number", scopes=("process",), minimum=NATIVE, maximum=NATIVE),
    _definition("xy_contour_compensation", "number", scopes=("process",)),
    _definition("xy_hole_compensation", "number", scopes=("process",)),
    _definition("raft_contact_distance", "number", scopes=_OBJECT_SCOPES, minimum=NATIVE),
    _definition("raft_expansion", "number", scopes=_OBJECT_SCOPES, minimum=NATIVE),
    _definition("raft_first_layer_density", "percent", scopes=_OBJECT_SCOPES, minimum=NATIVE, maximum=NATIVE),
    # Common exact-version source registrations; saved process copies only.
    _definition("flush_into_infill", "bool", scopes=("process",)),
    _definition("flush_into_objects", "bool", scopes=("process",)),
    _definition("flush_into_support", "bool", scopes=("process",)),
    _definition("interlocking_beam", "bool", scopes=("process",)),
    _definition("interlocking_beam_layer_count", "count", scopes=("process",), minimum=NATIVE),
    _definition("interlocking_beam_width", "number", scopes=("process",), minimum=NATIVE),
    _definition("interlocking_boundary_avoidance", "count", scopes=("process",), minimum=NATIVE),
    _definition("interlocking_depth", "count", scopes=("process",), minimum=NATIVE),
    _definition("interlocking_orientation", "number", scopes=("process",), minimum=NATIVE, maximum=NATIVE),
    _definition("mmu_segmented_region_interlocking_depth", "number", scopes=("process",), minimum=NATIVE),
    _definition("mmu_segmented_region_max_width", "number", scopes=("process",), minimum=NATIVE),
    _definition("prime_tower_enable_framework", "bool", scopes=("process",)),
    _definition("prime_tower_width", "number", scopes=("process",), minimum=NATIVE),
    _definition("resolution", "number", scopes=("process",), minimum=NATIVE),
    _definition("initial_layer_print_height", "number", scopes=("process",), minimum=NATIVE),
    _definition("skirt_height", "count", scopes=("process",), maximum=NATIVE),
    _definition("symmetric_infill_y_axis", "bool", scopes=_LAYER_SCOPES),
    _definition("wipe_tower_no_sparse_layers", "bool", scopes=("process",)),
    _definition("wipe_tower_rotation_angle", "number", scopes=("process",)),
    # Exact common saved-process surface and support registrations.
    _definition("draft_shield", "enum", scopes=("process",), values=('disabled', 'enabled')),
    _definition("fuzzy_skin", "enum", scopes=_LAYER_SCOPES, values=('none', 'external', 'all', 'allwalls')),
    _definition("fuzzy_skin_mode", "enum", scopes=_LAYER_SCOPES, values=('displacement', 'extrusion', 'combined')),
    _definition("fuzzy_skin_noise_type", "enum", scopes=_LAYER_SCOPES, values=('classic', 'perlin', 'billow', 'ridgedmulti', 'voronoi')),
    _definition("fuzzy_skin_persistence", "number", scopes=_LAYER_SCOPES, minimum=0.01, maximum=NATIVE),
    _definition("fuzzy_skin_point_distance", "number", scopes=_LAYER_SCOPES, minimum=0, maximum=5),
    _definition("fuzzy_skin_scale", "number", scopes=_LAYER_SCOPES, minimum=0.1, maximum=NATIVE),
    _definition("fuzzy_skin_thickness", "number", scopes=_LAYER_SCOPES, minimum=NATIVE, maximum=1),
    _definition("raft_first_layer_expansion", "number", scopes=_OBJECT_SCOPES, minimum=0),
    _definition("tree_support_tip_diameter", "number", scopes=_OBJECT_SCOPES, minimum=0.1, maximum=10),
    _definition("tree_support_wall_count", "count", scopes=_OBJECT_SCOPES, minimum=0, maximum=NATIVE),
    # Shared source bounds, saved process copies only. Percent and absolute are distinct.
    _definition("bottom_color_penetration_layers", "count", scopes=_LAYER_SCOPES, minimum=1),
    _definition("top_color_penetration_layers", "count", scopes=_LAYER_SCOPES, minimum=1),
    _definition("fill_multiline", "count", scopes=_LAYER_SCOPES, minimum=NATIVE, maximum=5),
    _definition("print_flow_ratio", "number", scopes=_LAYER_SCOPES, minimum=0.01, maximum=2),
    _definition("prime_tower_brim_width", "number", scopes=("process",), minimum=0),
    _definition("max_travel_detour_distance", "float_or_percent", scopes=("process",), minimum=NATIVE),
    _definition("seam_slope_start_height", "float_or_percent", scopes=("process",), minimum=NATIVE),
    _definition("spiral_mode_max_xy_smoothing", "float_or_percent", scopes=("process",), minimum=NATIVE, maximum=NATIVE),
    _definition("spiral_mode_smooth", "bool", scopes=("process",)),
    # Exact common declarations, saved process scope only.
    _definition("support_interface_bottom_layers", "count", scopes=("process",), minimum=NATIVE, maximum=100),
    _definition("slicing_mode", "enum", scopes=("process",), values=("regular", "even_odd", "close_holes")),
    _definition("counterbore_hole_bridging", "enum", scopes=("process",), values=("none", "partiallybridge", "sacrificiallayer")),
    _definition("ensure_vertical_shell_thickness", "enum", scopes=("process",),
                values=("none", "ensure_critical_only", "ensure_moderate", "ensure_all", "disabled", "partial", "enabled")),
    # Community catalogue crosswalk: native PrintConfig sources agree on
    # percentage semantics for these two options. Restrict to the common
    # percentage domain, not the Orca/Snapmaker absolute-mm alternative.
    _definition("seam_gap", "percent", scopes=("process",), minimum=NATIVE, maximum=100),
    _definition("wipe_speed", "percent", scopes=("process",), minimum=0.01, maximum=100),
    # Exact release gates below restrict the common bounded process subset.
    _definition("internal_bridge_flow", "number", scopes=("process",), minimum=0, maximum=2),
    _definition("bridge_density", "percent", scopes=("process",), minimum=10, maximum=120),
    _definition("internal_bridge_density", "percent", scopes=("process",), minimum=10, maximum=100),
    _definition("thick_internal_bridges", "bool", scopes=("process",)),
    _definition("dont_filter_internal_bridges", "enum", scopes=("process",), values=("disabled", "limited", "nofilter")),
)
# Exact Bambu .65 PrintConfig registrations permit zero for these process
# speed vectors; the pinned Orca and Snapmaker releases require >= 1.
_BAMBU_ZERO_SPEED_KEYS = frozenset({
    "top_surface_speed", "internal_solid_infill_speed", "gap_infill_speed",
    "initial_layer_speed", "bridge_speed",
})


_BRIDGE_TARGET_KEYS = frozenset(("internal_bridge_flow", "bridge_density", "internal_bridge_density", "thick_internal_bridges", "dont_filter_internal_bridges"))
# Orca 2.5.4 and 2.5.5 PrintConfig.cpp: exact native domains
# for these three numeric options match 2.5.2. Keep the other keys gated
# until they have independent native qualification on this version.
_ORCA254_BRIDGE_KEYS = frozenset(("internal_bridge_flow", "bridge_density", "internal_bridge_density"))


_PROCESS_RELEASES = (
    ("Snapmaker Orca", "2.4.3"), ("ElegooSlicer", "1.5.3.5"),
    ("Anycubic Slicer Next", "2.0.0.7"), ("Flash Studio Desktop", "1.7.26"),
)
_SHELL_PERCENT_RELEASES = (
    ("OrcaSlicer", "2.5.2"), ("OrcaSlicer", "2.5.5"),
    ("Snapmaker Orca", "2.4.2"), ("Bambu Studio", "02.09.02.65"),
) + _PROCESS_RELEASES


def _bridge_targets(key):
    targets = [("OrcaSlicer", "2.5.2"), ("Snapmaker Orca", "2.4.2")]
    if key in _ORCA254_BRIDGE_KEYS:
        targets.append(("OrcaSlicer", "2.5.4"))
    if key in _BRIDGE_TARGET_KEYS:
        targets.append(("OrcaSlicer", "2.5.5"))
        targets.extend(_PROCESS_RELEASES)
    return targets



_VERTICAL_SHELL_VALUES = {
    **{(name.casefold(), version): ("none", "ensure_critical_only", "ensure_moderate", "ensure_all")
       for name, version in _PROCESS_RELEASES},
    ("orcaslicer", "2.5.5"): ("none", "ensure_critical_only", "ensure_moderate", "ensure_all"),
    ("orcaslicer", "2.5.2"): ("none", "ensure_critical_only", "ensure_moderate", "ensure_all"),
    ("snapmaker orca", "2.4.2"): ("none", "ensure_critical_only", "ensure_moderate", "ensure_all"),
    ("bambu studio", "02.09.02.65"): ("disabled", "partial", "enabled"),
}


_COMMUNITY_PERCENT_KEYS = frozenset(("seam_gap", "wipe_speed"))
_COMMUNITY_PERCENT_TARGETS = frozenset((name.casefold(), version) for name, version in _SHELL_PERCENT_RELEASES)


def _target_item(item, target):
    if item["key"] in _COMMUNITY_PERCENT_KEYS:
        identity = (str((target or {}).get("name", "")).casefold(),
                    str((target or {}).get("version", "")))
        if identity not in _COMMUNITY_PERCENT_TARGETS:
            raise native.NativeCliError(f"{item['key']} requires a supported exact target")
    if item["key"] == "ensure_vertical_shell_thickness":
        identity = (str((target or {}).get("name", "")).casefold(), str((target or {}).get("version", "")))
        if identity not in _VERTICAL_SHELL_VALUES:
            raise native.NativeCliError("ensure_vertical_shell_thickness requires a supported exact target")
        return {**item, "values": _VERTICAL_SHELL_VALUES[identity]}
    if item["key"] in _BRIDGE_TARGET_KEYS:
        identity = (str((target or {}).get("name", "")).casefold(), str((target or {}).get("version", "")))
        targets = _bridge_targets(item["key"])
        if identity not in {(name.casefold(), version) for name, version in targets}:
            raise native.NativeCliError(f"{item['key']} is not supported for this exact target; requires one of {targets}")
        if identity in {("orcaslicer", "2.5.2"), ("orcaslicer", "2.5.4"), ("orcaslicer", "2.5.5")} and item["key"] in {"bridge_density", "internal_bridge_density"}:
            return {**item, "maximum": 125}
    if (item["key"] in _BAMBU_ZERO_SPEED_KEYS and target
            and str(target.get("name", "")).casefold() == "bambu studio"
            and str(target.get("version", "")) == "02.09.02.65"):
        return {**item, "minimum": 0}
    return item


_BY_KEY = {alias: item for item in _SETTINGS for alias in item["aliases"]}
ALLOWED_CHANGE_KEYS = tuple(_BY_KEY)
_PROFILE_FIELDS = {"native_settings", "native_filaments", "native_config", "profile_path", "selected_profile"}


def _schema(item):
    kind = item["kind"]
    if kind == "bool":
        result = {"type": "boolean"}
    elif kind == "enum":
        result = {"type": "string", "enum": list(item["values"])}
    elif kind == "float_or_percent":
        scalar = {"type": "number", **{b: item[b] for b in ("minimum", "maximum") if item[b] is not None}}
        result = {"oneOf": [scalar, {"type": "string", "pattern": r"^(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?%$"}],
                  "description": "Native absolute number or explicit percentage string; numeric bounds apply to either form."}
    elif kind == "speed_vector":
        scalar = {"type": "number", "minimum": 0 if item["key"] in _BAMBU_ZERO_SPEED_KEYS else item["minimum"]}
        result = {"oneOf": [scalar, {"type": "array", "items": dict(scalar), "minItems": 1}],
                  "description": "Native mm/s speed variants. A single value applies to all existing variants; multiple values are explicit ordered variants."}
    else:
        result = {"type": "integer" if kind == "count" else "number"}
        if kind == "height":
            result["exclusiveMinimum"] = 0
        for bound in ("minimum", "maximum"):
            if item[bound] is not None:
                result[bound] = item[bound]
        if kind == "count":
            result["maximum"] = min(result.get("maximum", _NATIVE_COUNT_MAX), _NATIVE_COUNT_MAX)
    if item["key"] in _BAMBU_ZERO_SPEED_KEYS:
        result["description"] += " Zero is supported only for Bambu Studio 02.09.02.65; other targets require at least 1."
    if item["key"] in _BRIDGE_TARGET_KEYS:
        targets = _bridge_targets(item["key"])
        result["x-native-targets"] = [{"name": name, "version": version} for name, version in targets]
        result["description"] = "Saved process only; exact targets listed in x-native-targets."
        if item["key"] in {"bridge_density", "internal_bridge_density"}:
            result["maximum"] = 125
            result["description"] = f"Saved process only; listed OrcaSlicer versions: 10-125%; other listed targets: 10-{item['maximum']}%. Other targets unsupported."
    if item["key"] in _COMMUNITY_PERCENT_KEYS:
        result["description"] = "Saved process percentage only; absolute values in native Orca/Snapmaker are not exposed by this action."
        result["x-native-targets"] = [
            {"name": name, "version": version} for name, version in
            _SHELL_PERCENT_RELEASES]
    if item["key"] == "ensure_vertical_shell_thickness":
        result["description"] = "Saved process only; enum values differ by exact installed slicer. No cross-family aliasing."
        result["x-native-targets"] = [
            {"name": display, "version": version, "enum": list(_VERTICAL_SHELL_VALUES[(display.casefold(), version)])}
            for display, version in _SHELL_PERCENT_RELEASES
        ]
    result["x-native-scopes"] = list(item["scopes"])
    return result


CHANGE_PROPERTIES = {key: _schema(item) for key, item in _BY_KEY.items()}


def _value(value: Any, kind: str, key: str, *, count_minimum: int = 0, percent_maximum: float = 100) -> float | int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise native.NativeCliError(f"{key} must be a finite numeric value")
    if isinstance(value, str):
        value = value.strip()
        if not value:
            raise native.NativeCliError(f"{key} cannot be empty")
        if value.endswith("%"):
            if kind != "percent":
                raise native.NativeCliError(f"{key} does not accept percentages")
            value = value[:-1].strip()
    if kind == "count":
        # Do not round a decimal string through binary float before checking
        # integrality and the native signed-int representation limit.
        try:
            count = Decimal(value)
        except (InvalidOperation, ValueError, OverflowError) as error:
            raise native.NativeCliError(f"{key} must be numeric") from error
        if not count.is_finite() or count < count_minimum or count > _NATIVE_COUNT_MAX:
            raise native.NativeCliError(f"{key} must be an integer from {count_minimum} to {_NATIVE_COUNT_MAX}")
        if count != count.to_integral_value():
            raise native.NativeCliError(f"{key} must be an integer")
        return int(count)
    try:
        number = float(value)
    except (ValueError, OverflowError) as error:
        raise native.NativeCliError(f"{key} must be numeric") from error
    if not math.isfinite(number):
        raise native.NativeCliError(f"{key} must be finite")
    if kind == "height" and number <= 0:
        raise native.NativeCliError("layer_height must be greater than zero")
    if kind == "percent" and not 0 <= number <= percent_maximum:
        raise native.NativeCliError(f"{key} must be between 0 and {percent_maximum} percent")
    return number


def _typed_value(value: Any, item: dict[str, Any], key: str) -> Any:
    kind = item["kind"]
    if kind == "bool":
        if isinstance(value, bool):
            return value
        # Retained native recipe metadata uses ConfigOptionBool's 0/1 strings.
        if isinstance(value, str) and value in {"0", "1"}:
            return value == "1"
        raise native.NativeCliError(f"{key} must be a boolean")
    if kind == "enum":
        if not isinstance(value, str) or value not in item["values"]:
            raise native.NativeCliError(f"{key} must be one of: " + ", ".join(item["values"]))
        return value
    if kind == "speed_vector":
        values = value.split(",") if isinstance(value, str) else value if isinstance(value, list) else [value]
        if not values:
            raise native.NativeCliError(f"{key} requires at least one speed")
        scalar = {**item, "kind": "number"}
        return [_typed_value(number, scalar, key) for number in values]
    if kind == "float_or_percent":
        percent = isinstance(value, str) and value.strip().endswith("%")
        token = value.strip()[:-1] if percent else value
        number = _typed_value(token, {**item, "kind": "number"}, key)
        return format(number, ".15g") + ("%" if percent else "")
    # Negative sentinels are accepted only for explicitly declared count minima.
    count_minimum = min(0, item["minimum"]) if kind == "count" and item["minimum"] is not None else 0
    number = _value(value, kind, key, count_minimum=count_minimum,
                    percent_maximum=max(100, item["maximum"] or 100) if kind == "percent" else 100)
    if item["minimum"] is not None and number < item["minimum"]:
        raise native.NativeCliError(f"{key} must be at least {item['minimum']}")
    if item["maximum"] is not None and number > item["maximum"]:
        raise native.NativeCliError(f"{key} must be at most {item['maximum']}")
    return number


def normalize_changes(changes: Any, mode: str = "orca", scope: str = "process", *, target: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Validate typed values and expose native JSON and metadata representations.

    The shared scope restrictions describe registered native setting classes,
    not live capability claims. Every execution must verify saved readback.
    """
    if mode not in {"orca", "prusa"} or scope not in _ALL_SCOPES:
        raise native.NativeCliError("Unknown native setting family or scope")
    if not isinstance(changes, dict) or not changes:
        raise native.NativeCliError("changes must be a nonempty object of supported process settings")
    if any(not isinstance(key, str) or key not in ALLOWED_CHANGE_KEYS for key in changes):
        raise native.NativeCliError("Unsupported process setting; allowed keys: " + ", ".join(ALLOWED_CHANGE_KEYS))
    result: dict[str, dict[str, Any]] = {}
    for item in _SETTINGS:
        present = [key for key in item["aliases"] if key in changes]
        if len(present) > 1:
            raise native.NativeCliError("Use only one alias for the same setting: " + ", ".join(present))
        if not present:
            continue
        key = present[0]
        if scope not in item["scopes"]:
            raise native.NativeCliError(f"{key} is not supported at {scope} scope")
        if mode == "prusa" and item["prusa_key"] is None:
            raise native.NativeCliError(f"{key} has no verified Prusa-family mapping")
        kind = item["kind"]
        effective_item = _target_item(item, target) if mode == "orca" and scope == "process" else item
        value = _typed_value(changes[key], effective_item, key)
        if kind == "bool":
            serialized = "1" if value else "0"
        elif kind == "enum":
            serialized = value
        elif kind == "speed_vector":
            serialized = ",".join(format(number, ".15g") for number in value)
        elif kind in ("count", "float_or_percent"):
            serialized = str(value)
        else:
            serialized = format(value, ".15g") + ("%" if kind == "percent" else "")
        result[item["prusa_key"] if mode == "prusa" else item["key"]] = {
            "requested_key": key, "requested_value": changes[key], "kind": kind,
            "normalized_value": value, "serialized_value": serialized,
            "native_json_value": serialized.split(",") if kind == "speed_vector" else serialized,
            "scopes": list(item["scopes"]),
            **({"target_minimum": effective_item["minimum"]} if effective_item["minimum"] != item["minimum"] else {}),
            **({"target_maximum": effective_item["maximum"]} if effective_item["maximum"] != item["maximum"] else {}),
        }
    return result


# Keep the existing module-level helper used by recipe adapters compatible.
_changes = normalize_changes


def native_setting_value(spec: dict[str, Any], existing: Any = None) -> Any:
    """Retain an existing native speed-vector cardinality for a single value."""
    value = spec["native_json_value"]
    if spec["kind"] == "speed_vector":
        return value * len(existing) if len(value) == 1 and isinstance(existing, list) and existing else list(value)
    return value


def native_values_equal(left: Any, right: Any) -> bool:
    """Compare native scalar/array values, retaining percent and array identity.

    This generic comparator never broadcasts arrays or treats percentages as
    absolute values. The explicitly typed speed matcher handles broadcast.
    """
    if isinstance(left, list) or isinstance(right, list):
        return (isinstance(left, list) and isinstance(right, list) and len(left) == len(right)
                and all(native_values_equal(a, b) for a, b in zip(left, right)))
    if isinstance(left, dict) or isinstance(right, dict) or left is None or right is None:
        return type(left) is type(right) and left == right
    def number(value):
        percent = isinstance(value, str) and value.strip().endswith("%")
        token = value.strip()[:-1].strip() if percent else value
        if not isinstance(token, (str, int, float)):
            raise ValueError("Not a native number")
        parsed = float(token)
        if not math.isfinite(parsed):
            raise OverflowError("Nonfinite native number")
        return parsed, percent
    try:
        a, ap = number(left)
        b, bp = number(right)
    except OverflowError:
        return False
    except (ValueError, TypeError):
        return type(left) is type(right) and left == right
    return ap == bp and math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def setting_matches(actual: Any, spec: dict[str, Any]) -> bool:
    """Verify one saved native setting against its normalized typed request."""
    item = _BY_KEY.get(spec.get("requested_key"))
    if item is None:
        return False
    if item["key"] in _COMMUNITY_PERCENT_KEYS and (
            not isinstance(actual, str) or not actual.strip().endswith("%")):
        return False
    try:
        effective = {**item, **{bound: spec["target_" + bound] for bound in ("minimum", "maximum")
                                 if "target_" + bound in spec}}
        value = _typed_value(actual, effective, spec["requested_key"])
    except (TypeError, ValueError, KeyError):
        return False
    expected = spec["normalized_value"]
    if item["kind"] == "count":
        return value == expected
    if item["kind"] == "speed_vector" and len(expected) == 1:
        return bool(value) and all(native_values_equal(number, expected[0]) for number in value)
    return native_values_equal(value, expected)


def _read_settings(path: Path, mode: str) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8-sig")
    if mode != "prusa":
        settings = json.loads(text)
        if not isinstance(settings, dict) or not settings:
            raise native.NativeCliError("Native settings export is not a nonempty JSON object")
        return settings
    parser = configparser.ConfigParser(interpolation=None, strict=True)
    parser.optionxform = str
    parser.read_string("[native_profile]\n" + text)
    if parser.sections() != ["native_profile"] or not parser["native_profile"]:
        raise native.NativeCliError("Expected the native flat Prusa settings INI")
    return dict(parser["native_profile"])


def _write_settings(path: Path, settings: dict[str, Any], mode: str) -> None:
    if mode != "prusa":
        text = json.dumps(settings, indent=2, ensure_ascii=False) + "\n"
    else:
        parser = configparser.ConfigParser(interpolation=None)
        parser.optionxform = str
        parser.read_dict({"native_profile": settings})
        stream = io.StringIO()
        parser.write(stream)
        # The slicer's saved INI is flat; the synthetic parser section is not a
        # native option. ConfigParser owns all value serialization/escaping.
        text = stream.getvalue().partition("\n")[2]
    with path.open("x", encoding="utf-8", newline="\n") as output:
        output.write(text)


def _geometry_check(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    comparison = native._geometry_comparison(before, after)
    checks = comparison["checks"]
    for side in ("min", "max"):
        left, right = before.get("bbox_mm", {}).get(side), after.get("bbox_mm", {}).get(side)
        checks["bbox_" + side] = (isinstance(left, (list, tuple)) and isinstance(right, (list, tuple))
                                 and len(left) == len(right) == 3
                                 and all(math.isclose(float(x), float(y), rel_tol=1e-7, abs_tol=0.001)
                                         for x, y in zip(left, right)))
    comparison["status"] = "passed" if comparison["status"] == "passed" and all(checks.values()) else "failed"
    comparison["scope"] = "Original and saved copy bounds/counts; not full mesh, painting or object-override equivalence."
    return comparison


def configure_project_copy(target: dict[str, Any], input3mf: str | Path, output3mf: str | Path,
                           workspace: str | Path, changes: dict[str, Any], *, timeout: float = 120,
                           geometry_reader: native.GeometryReader | None = None) -> dict[str, Any]:
    """Edit registered bounded process settings in a new native project copy.

    Both family spellings are accepted; duplicate aliases are rejected. Selected
    CLI profile overrides are excluded: the saved project's effective settings
    are the baseline and the final settings readback has no generated override.
    No pre-existing GUI, source project, or selected profile is modified.
    """
    mode = native._target_mode(target)
    requested = _changes(changes, mode, target=target)
    timeout = native._number(timeout, "timeout", positive=True)
    if Path(input3mf).suffix.casefold() != ".3mf":
        raise native.NativeCliError("Configuration editing requires a saved 3MF project")
    source, destination, root = native._validate_paths(target, input3mf, output3mf, workspace)
    run_dir = root / "native-configurations" / uuid.uuid4().hex
    run_dir.mkdir(parents=True)
    reader = geometry_reader or inspect_3mf
    saved_target = {key: value for key, value in target.items() if key not in _PROFILE_FIELDS}
    result: dict[str, Any] = {
        "status": "failed", "method": "native_settings_project_copy", "scope": "project_file",
        "profile_source": "saved_project", "gui_session_modified": False,
        "target": {key: target[key] for key in ("id", "name", "path", "version", "family") if key in target},
        "input": {"path": str(source), "sha256": native._sha256(source)},
        "requested_changes": changes, "applied_settings": requested,
        "requested_effects_verified": False, "evidence_directory": str(run_dir),
        "receipt_path": str(run_dir / "receipt.json"),
        "verification_scope": "native_copy_reopen_bounds_and_saved_global_process_settings",
        "limitations": ["Global saved-project process settings only; GUI state and object overrides are not edited.",
                        "The native application may add default fields or preset metadata; additions are reported."],
    }
    try:
        result["input"]["geometry"] = reader(str(source))
        suffix = ".ini" if mode == "prusa" else ".json"
        before_path, modified_path, after_path = (run_dir / (name + suffix) for name in ("before", "modified", "after"))
        result["settings_before"] = export_settings(saved_target, source, before_path, root, timeout=timeout)
        if "execution" in result["settings_before"]:
            result["execution"] = result["settings_before"]["execution"]
        if result["settings_before"]["status"] != "verified":
            raise native.NativeCliError("Selected native slicer could not export the saved project's settings")
        before = _read_settings(before_path, mode)
        missing = sorted(set(requested) - set(before))
        if missing:
            raise native.NativeCliError("Requested settings are absent from the native export: " + ", ".join(missing))
        modified = dict(before)
        for key, value in requested.items():
            modified[key] = native_setting_value(value, before[key])
            value["before"] = before[key]
        tracking_updates = {}
        if mode != "prusa":
            # Stock --load-settings accepts user process presets, whereas its
            # own --export-settings emits from=project. Only this metadata
            # envelope changes; native code retains ownership of all resolution.
            envelope = {"from": "User", "type": "process"}
            if isinstance(before.get("print_settings_id"), str) and before["print_settings_id"]:
                envelope["name"] = before["print_settings_id"]
            # Full project exports use the print-prefixed field. A loaded
            # process preset uses the unprefixed field in native compatibility
            # checks. Copy only the project's existing list; never invent one.
            if "compatible_printers" not in before and isinstance(before.get("print_compatible_printers"), list):
                envelope["compatible_printers"] = before["print_compatible_printers"]
            result["load_envelope_adaptation"] = {
                key: {"before": before.get(key), "after": value} for key, value in envelope.items() if before.get(key) != value}
            modified.update(envelope)
            # Stock Orca 2.5.2 and 2.5.5: any
            # nonempty tracking slot makes native reopen refresh unlisted keys
            # from the system preset. Preserve the opaque existing slot text
            # and append only our fixed simple identifiers. Native Config.cpp
            # uses this same semicolon form; no inheritance parser is added.
            tracking = before.get("different_settings_to_system")
            if (str(target.get("name", "")).casefold() == "orcaslicer"
                    and str(target.get("version", "")) in {"2.5.2", "2.5.5"}
                    and isinstance(tracking, list) and tracking and any(tracking)):
                if not all(isinstance(slot, str) for slot in tracking):
                    raise native.NativeCliError("Native override-tracking slots must be strings")
                missing = [key for key in requested if f";{key};" not in f";{tracking[0]};"]
                if missing:
                    updated_tracking = list(tracking)
                    updated_tracking[0] += (";" if updated_tracking[0] else "") + ";".join(missing)
                    modified["different_settings_to_system"] = updated_tracking
                    tracking_updates["different_settings_to_system"] = {"before": tracking, "after": updated_tracking}
                    result["native_tracking_updates"] = tracking_updates
        _write_settings(modified_path, modified, mode)
        # Read our serialized native file back before passing it to the slicer.
        if _read_settings(modified_path, mode) != modified:
            raise native.NativeCliError("Modified native settings did not survive file serialization")
        result["modified_settings"] = {"path": str(modified_path), "sha256": native._sha256(modified_path),
                                       "size_bytes": modified_path.stat().st_size}
        configured_target = dict(saved_target)
        if mode == "prusa":
            configured_target["native_config"] = str(modified_path)
        else:
            configured_target["native_settings"] = [str(modified_path)]
            configured_target["native_filaments"] = []
        result["native_copy"] = native.run_native(configured_target, source, destination, {}, root,
                                                   timeout=timeout, geometry_reader=reader)
        native_copy = result["native_copy"]
        if "execution" in native_copy:
            result["execution"] = native_copy["execution"]
        if "artifact" in native_copy:
            result["artifact"] = native_copy["artifact"]
        if native_copy["status"] != "verified":
            raise native.NativeCliError("Native configured project export/reopen failed: " + native_copy.get("error", native_copy["status"]))
        result["geometry_check"] = _geometry_check(result["input"]["geometry"], native_copy["artifact"]["geometry"])
        if result["geometry_check"]["status"] != "passed":
            raise native.NativeCliError("Native process configuration changed the project's measured geometry or placement")
        result["settings_after"] = export_settings(saved_target, destination, after_path, root, timeout=timeout)
        if result["settings_after"]["status"] != "verified":
            raise native.NativeCliError("Selected native slicer could not independently read the saved copy's settings")
        after = _read_settings(after_path, mode)
        checks = {}
        for key, value in requested.items():
            value["after"] = after.get(key)
            checks[key] = key in after and setting_matches(after[key], value)
        tracking_checks = {key: after.get(key) == value["after"] for key, value in tracking_updates.items()}
        unexpected = sorted(key for key in before if key not in requested and key not in tracking_updates
                            and (key not in after or before[key] != after[key]))
        additions = {key: after[key] for key in after if key not in before}
        result["settings_verification"] = {
            "status": "passed" if all(checks.values()) and all(tracking_checks.values()) and not unexpected else "failed",
            "readback_profile_source": "saved_project_without_generated_override", "requested_values": checks,
            "preexisting_unrequested_settings_preserved": not unexpected,
            "preservation_excludes_recorded_native_tracking_metadata": list(tracking_updates),
            "native_tracking_updates_persisted": tracking_checks,
            "unexpected_changed_or_removed_keys": unexpected, "native_added_settings": additions,
            "before_entry_count": len(before), "after_entry_count": len(after),
        }
        if result["settings_verification"]["status"] != "passed":
            raise native.NativeCliError("Native saved-project settings did not match the requested bounded edit")
        result.update(status="verified", requested_effects_verified=True)
        return result
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, configparser.Error) as error:
        result.update(status="failed", requested_effects_verified=False, error=str(error))
        return result
    finally:
        _finish(result, source, run_dir)
        if result["status"] != "verified" and result.get("requested_effects_verified"):
            result["requested_effects_verified"] = False
            (run_dir / "receipt.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
