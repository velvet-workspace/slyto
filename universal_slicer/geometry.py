"""Read-only geometry readback for original slicer 3MF projects.

The matrix helpers and recursive object walk are adapted from first-party
CreativeCraft/ThreeMfArchiveProbe.py (installed source SHA-256
b5dd90ce9acdf7163a2398ecf8ae528404f85a0d3bd0e7943e5198c016b4ea97).
Unlike that probe, this module follows the OPC root and production-extension
model references. Archive limits match scripts/vf_3mf_audit.py. No extraction,
slicer invocation or model modification occurs.

3MF matrix layout and path semantics:
https://github.com/3MFConsortium/spec_core/blob/master/3MF%20Core%20Specification.md
https://github.com/3MFConsortium/spec_production/blob/master/3MF%20Production%20Extension.md

Bounds describe all root build items, including non-printable ones. This is
saved-file geometry, not active GUI state, topology certification or print QA.
Mixed-unit model parts are rejected rather than assigning ambiguous semantics.
"""
from __future__ import annotations

import hashlib
import math
import posixpath
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
PRODUCTION = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
RELATIONSHIPS = "http://schemas.openxmlformats.org/package/2006/relationships"
MODEL_RELATIONSHIP = "http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"
SCALE_TO_MM = {"micron": .001, "millimeter": 1.0, "centimeter": 10.0,
               "inch": 25.4, "foot": 304.8, "meter": 1000.0}
MAX_BYTES = 300_000_000
MAX_ENTRIES = 5000
MAX_DEPTH = 128
MAX_WALK_VERTICES = 10_000_000
MAX_WALK_REFERENCES = 100_000


class GeometryError(ValueError):
    """A file cannot provide trustworthy supported 3MF mesh geometry."""


def _q(tag: str) -> str:
    return "{" + CORE + "}" + tag


# Reused coordinate convention from ThreeMfArchiveProbe; 3MF's twelve values
# become an affine column-vector matrix, with translation in the final column.
def identity():
    return [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]


def parse_transform(value):
    if not value:
        return identity()
    try:
        vals = [float(x) for x in value.split()]
    except (ValueError, TypeError) as exc:
        raise GeometryError("invalid_transform") from exc
    if len(vals) != 12 or not all(math.isfinite(x) for x in vals):
        raise GeometryError("transform_requires_12_finite_numbers")
    matrix = identity()
    for col in range(4):
        for row in range(3):
            matrix[row][col] = vals[col * 3 + row]
    return matrix


def matmul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4))
             for j in range(4)] for i in range(4)]


def apply(matrix, vertex):
    q = [vertex[0], vertex[1], vertex[2], 1.0]
    return [sum(matrix[i][k] * q[k] for k in range(4)) for i in range(3)]


def instances_have_identity_linear(geometry: dict, object_id: str | None = None,
                                   *, tolerance: float = 1e-9) -> bool:
    """Check the object-to-build frame of every selected logical object's instance.

    ``object_id`` is the stable ``objects[].id`` (model part plus resource ID),
    not the instance index. Omit it to check every root build item. Translations
    are allowed; rotations, scaling, mirroring and shear are not identity linear
    transforms. Component/volume transforms are intentionally not this frame.
    Missing or malformed readback never establishes identity.
    """
    if (isinstance(tolerance, bool) or not isinstance(tolerance, (int, float))
            or not math.isfinite(tolerance) or tolerance < 0):
        raise GeometryError("identity_tolerance_requires_nonnegative_finite_number")
    if not isinstance(geometry, dict) or geometry.get("status") != "PASS":
        return False
    if object_id is not None and (not isinstance(object_id, str) or not object_id):
        return False
    rows = geometry.get("objects")
    if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) for row in rows):
        return False
    selected = [row for row in rows if object_id is None or row.get("id") == object_id]
    if not selected:
        return False
    for row in selected:
        transform = row.get("build_transform")
        if (not isinstance(transform, dict) or transform.get("from_frame") != "object"
                or transform.get("to_frame") != "build"
                or transform.get("convention") != "column_vector"):
            return False
        linear = transform.get("linear_3x3")
        if (not isinstance(linear, (list, tuple)) or len(linear) != 3
                or any(not isinstance(axis, (list, tuple)) or len(axis) != 3 for axis in linear)):
            return False
        for row_index, axis in enumerate(linear):
            for col_index, value in enumerate(axis):
                if (isinstance(value, bool) or not isinstance(value, (int, float))
                        or not math.isfinite(value)
                        or not math.isclose(value, float(row_index == col_index),
                                            rel_tol=0, abs_tol=tolerance)):
                    return False
    return True


class _Bounds:
    def __init__(self):
        self.minimum = [math.inf] * 3
        self.maximum = [-math.inf] * 3
        self.count = 0

    def add(self, vertex):
        if not all(math.isfinite(x) for x in vertex):
            raise GeometryError("nonfinite_transformed_vertex")
        for axis in range(3):
            self.minimum[axis] = min(self.minimum[axis], vertex[axis])
            self.maximum[axis] = max(self.maximum[axis], vertex[axis])
        self.count += 1

    def merge(self, other):
        if other.count:
            self.add(other.minimum)
            self.add(other.maximum)

    def result(self, scale):
        if not self.count:
            raise GeometryError("build_item_has_no_mesh_vertices")
        low = [v * scale for v in self.minimum]
        high = [v * scale for v in self.maximum]
        dimensions = [hi - lo for lo, hi in zip(low, high)]
        if not all(math.isfinite(v) for v in low + high + dimensions):
            raise GeometryError("nonfinite_geometry_bounds")
        return {"min": low, "max": high}, dimensions


def _part_path(reference: str, owner: str = "") -> str:
    """Resolve an OPC URI inside the archive; never a filesystem/HTTP path."""
    if not isinstance(reference, str) or not reference:
        raise GeometryError("missing_model_part_path")
    parsed = urlsplit(reference)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
        raise GeometryError("external_or_ambiguous_model_part_path")
    decoded = unquote(parsed.path)
    if "\\" in decoded or "\x00" in decoded or ":" in decoded:
        raise GeometryError("invalid_model_part_path")
    if decoded.startswith("/"):
        candidate = decoded[1:]
    else:
        candidate = posixpath.join(posixpath.dirname(owner), decoded)
    normalized = posixpath.normpath(candidate)
    if normalized in ("", ".", "..") or normalized.startswith("../"):
        raise GeometryError("model_part_path_escapes_archive")
    return normalized


def _read_xml(archive, part):
    try:
        raw = archive.read(part)
    except KeyError as exc:
        raise GeometryError("missing_model_part:" + part) from exc
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise GeometryError("xml_entities_not_supported")
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise GeometryError("invalid_xml:" + part) from exc


def _root_part(archive, names):
    if "[Content_Types].xml" not in names or "_rels/.rels" not in names:
        raise GeometryError("missing_opc_package_metadata")
    root = _read_xml(archive, "_rels/.rels")
    if root.tag != "{" + RELATIONSHIPS + "}Relationships":
        raise GeometryError("invalid_opc_relationships_namespace")
    refs = [node for node in root
            if node.tag == "{" + RELATIONSHIPS + "}Relationship"
            and node.get("Type") == MODEL_RELATIONSHIP]
    if len(refs) != 1 or refs[0].get("TargetMode", "Internal") != "Internal":
        raise GeometryError("one_internal_root_model_relationship_required")
    return _part_path(refs[0].get("Target", ""))


def _archive_geometry(archive, names):
    main_part = _root_part(archive, names)
    models = {}
    counts = {"vertices": 0, "triangles": 0, "references": 0, "transforms": 0}
    mesh_cache = {}

    def model(part):
        if part in models:
            return models[part]
        root = _read_xml(archive, part)
        if root.tag != _q("model"):
            raise GeometryError("invalid_model_namespace:" + part)
        unit = root.get("unit", "millimeter")
        if unit not in SCALE_TO_MM:
            raise GeometryError("unsupported_unit:" + unit)
        if models and unit != models[main_part]["unit"]:
            raise GeometryError("mixed_model_units_unsupported")
        resources = root.find(_q("resources"))
        if resources is None:
            raise GeometryError("model_resources_missing:" + part)
        objects = {}
        for node in resources.findall(_q("object")):
            oid = node.get("id")
            if not oid or oid in objects:
                raise GeometryError("missing_or_duplicate_object_id:" + part)
            objects[oid] = node
        models[part] = {"root": root, "objects": objects, "unit": unit}
        return models[part]

    main = model(main_part)
    scale = SCALE_TO_MM[main["unit"]]
    build = main["root"].find(_q("build"))
    if build is None:
        raise GeometryError("root_build_missing")

    def target(node, part):
        external = node.get("{" + PRODUCTION + "}path")
        if external is not None:
            # Production extension permits cross-file links only in root model.
            if part != main_part or not external.startswith("/"):
                raise GeometryError("invalid_production_component_path")
            part = _part_path(external)
        oid = node.get("objectid")
        if not oid:
            raise GeometryError("component_objectid_missing")
        return part, oid

    def mesh_data(part, oid, mesh):
        key = (part, oid)
        if key in mesh_cache:
            return mesh_cache[key]
        verts = mesh.find(_q("vertices"))
        tris = mesh.find(_q("triangles"))
        if verts is None or tris is None:
            raise GeometryError("mesh_vertices_or_triangles_missing")
        points = []
        for node in verts.findall(_q("vertex")):
            try:
                point = tuple(float(node.attrib[axis]) for axis in ("x", "y", "z"))
            except (ValueError, KeyError) as exc:
                raise GeometryError("invalid_vertex") from exc
            if not all(math.isfinite(v) for v in point):
                raise GeometryError("nonfinite_vertex")
            points.append(point)
            if len(points) > MAX_WALK_VERTICES:
                raise GeometryError("geometry_vertex_budget_exceeded")
        triangles = 0
        for node in tris.findall(_q("triangle")):
            try:
                indices = [int(node.attrib[key]) for key in ("v1", "v2", "v3")]
            except (KeyError, ValueError) as exc:
                raise GeometryError("invalid_triangle_indices") from exc
            if len(set(indices)) != 3 or any(i < 0 or i >= len(points) for i in indices):
                raise GeometryError("invalid_triangle_indices")
            triangles += 1
        if not points or not triangles:
            raise GeometryError("empty_mesh")
        mesh_cache[key] = points, triangles
        return points, triangles

    def walk_object(part, oid, world, stack, measured, mesh_parts, component_path=()):
        key = (part, oid)
        if key in stack:
            raise GeometryError("cyclic_component_reference")
        if len(stack) >= MAX_DEPTH:
            raise GeometryError("component_depth_budget_exceeded")
        counts["references"] += 1
        if counts["references"] > MAX_WALK_REFERENCES:
            raise GeometryError("component_reference_budget_exceeded")
        data = model(part)
        obj = data["objects"].get(oid)
        if obj is None:
            raise GeometryError("missing_referenced_object:" + part + "#" + oid)
        mesh = obj.find(_q("mesh"))
        components = obj.find(_q("components"))
        if mesh is not None and components is not None:
            raise GeometryError("object_has_mesh_and_components")
        if mesh is not None:
            points, triangles = mesh_data(part, oid, mesh)
            counts["vertices"] += len(points)
            counts["triangles"] += triangles
            if counts["vertices"] > MAX_WALK_VERTICES:
                raise GeometryError("geometry_vertex_budget_exceeded")
            leaf_bounds = _Bounds()
            for point in points:
                transformed = apply(world, point)
                measured.add(transformed)
                leaf_bounds.add(transformed)
            leaf_bbox, leaf_dimensions = leaf_bounds.result(scale)
            mesh_parts.append({
                "id": part + "#" + oid, "model_part": part, "object_id": oid,
                "component_path": list(component_path),
                "resource_path": [{"model_part": p, "object_id": i} for p, i in stack + (key,)],
                "bbox_mm": leaf_bbox, "dimensions_mm": leaf_dimensions,
                "vertices": len(points), "triangles": triangles,
            })
        elif components is not None:
            children = components.findall(_q("component"))
            if not children:
                raise GeometryError("empty_components")
            for child_index, child in enumerate(children):
                child_part, child_id = target(child, part)
                child_t = parse_transform(child.get("transform"))
                counts["transforms"] += bool(child.get("transform"))
                walk_object(child_part, child_id, matmul(world, child_t),
                            stack + (key,), measured, mesh_parts, component_path + (child_index,))
        else:
            raise GeometryError("unsupported_object_geometry")

    rows = []
    unique = set()
    overall = _Bounds()
    for index, item in enumerate(build.findall(_q("item"))):
        part, oid = target(item, main_part)
        key = (part, oid)
        unique.add(key)
        data = model(part)
        transform = parse_transform(item.get("transform"))
        counts["transforms"] += bool(item.get("transform"))
        measured = _Bounds()
        mesh_parts = []
        before_vertices, before_triangles = counts["vertices"], counts["triangles"]
        walk_object(part, oid, transform, (), measured, mesh_parts)
        bbox, dimensions = measured.result(scale)
        overall.merge(measured)
        stable_id = part + "#" + oid
        rows.append({
            "id": stable_id, "instance_id": stable_id + "@" + str(index),
            "index": index, "object_id": oid, "model_part": part,
            "name": data["objects"][oid].get("name"),
            "printable": item.get("printable", "1") not in ("0", "false"),
            "vertices": counts["vertices"] - before_vertices,
            "triangles": counts["triangles"] - before_triangles,
            "bbox_mm": bbox, "dimensions_mm": dimensions,
            "mesh_parts": mesh_parts,
            "build_transform": {
                "from_frame": "object", "to_frame": "build",
                "convention": "column_vector",
                "linear_3x3": [axis[:3] for axis in transform[:3]],
                "translation_mm": [transform[axis][3] * scale for axis in range(3)],
            },
        })
    if not rows:
        raise GeometryError("root_build_is_empty")
    bbox, dimensions = overall.result(scale)
    metadata = [{"name": n.get("name"), "value": n.text or ""}
                for n in main["root"].findall(_q("metadata"))]
    return {
        "schema": "velvetos.slicer.saved-geometry.v1",
        "status": "PASS", "geometry_scope": "all_root_build_items",
        "dimensions_mm": dimensions, "bbox_mm": bbox,
        "object_count": len(unique), "instance_count": len(rows), "objects": rows,
        "vertices": counts["vertices"], "triangles": counts["triangles"],
        "transforms_applied": counts["transforms"], "unit": main["unit"],
        "scale_to_mm": scale, "root_model_part": main_part,
        "model_parts": sorted(models),
        "resource_object_count": sum(len(m["objects"]) for m in models.values()),
        "metadata": metadata,
        "gcode_embedded": any(n.lower().endswith(".gcode") for n in names),
        "active_gui_state": False, "print_ready": False,
    }


def inspect_3mf(path: str | Path) -> dict:
    """Measure built meshes in a saved 3MF without changing or extracting it.

    objects contains one row per root build item (instance). object_count counts
    distinct (model part, resource ID) pairs referenced by those items;
    component mesh resources are not extra logical objects. Each row includes
    its root build item's object-to-build linear transform and translation;
    nested component transforms are already applied to the measured geometry.
    Its mesh_parts list retains each traversed mesh leaf's package resource ID,
    component path, transformed bounds and counts without changing aggregates.
    """
    source = Path(path).expanduser().resolve()
    if not source.is_file() or source.suffix.lower() != ".3mf":
        raise GeometryError("existing_3mf_required")
    if source.stat().st_size > MAX_BYTES:
        raise GeometryError("archive_compressed_size_limit")
    before = source.stat()
    digest = hashlib.sha256()
    try:
        # Hold a single descriptor for hashing and parsing the same archive.
        with source.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
            stream.seek(0)
            with zipfile.ZipFile(stream) as archive:
                infos = archive.infolist()
                names = [info.filename for info in infos]
                if len(names) > MAX_ENTRIES or len(names) != len(set(names)):
                    raise GeometryError("archive_entry_limit_or_duplicates")
                if sum(info.file_size for info in infos) > MAX_BYTES:
                    raise GeometryError("archive_uncompressed_size_limit")
                if any(info.flag_bits & 1 for info in infos):
                    raise GeometryError("encrypted_archive_not_supported")
                if archive.testzip() is not None:
                    raise GeometryError("archive_crc_failure")
                result = _archive_geometry(archive, names)
                result["archive"] = {"entries": len(names),
                                     "uncompressed_bytes": sum(i.file_size for i in infos)}
        after = source.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) != (
                after.st_size, after.st_mtime_ns, after.st_ino):
            raise GeometryError("source_changed_during_readback")
    except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
        raise GeometryError("archive_read_failed:" + str(exc)) from exc
    result.update(path=str(source), bytes=before.st_size, sha256=digest.hexdigest())
    return result
