"""Stage the single solid returned by Flash 1.7.26 for native project export."""
import json
import math
import struct
import uuid
import zipfile
import zlib
from pathlib import Path

from . import native_cli as native
from .geometry import inspect_3mf
from .native_exports import export_settings, _publish
from .native_mesh import transform_mesh_copy


def _mesh(data):
    if len(data) < 84:
        raise ValueError("Missing binary STL header")
    count, = struct.unpack_from("<I", data, 80)
    if not 0 < count <= 200000 or len(data) != 84 + 50 * count:
        raise ValueError("Expected a single native binary STL of up to 200000 facets")
    vertices, faces = {}, []
    for pos in range(96, len(data), 50):
        tri = []
        for i in (0, 12, 24):
            point = struct.unpack_from("<fff", data, pos+i)
            if not all(math.isfinite(v) for v in point):
                raise ValueError("Nonfinite vertex")
            tri.append(vertices.setdefault(point, len(vertices)))
        faces.append(tuple(tri))
    lo = [min(p[i] for p in vertices) for i in range(3)]
    hi = [max(p[i] for p in vertices) for i in range(3)]
    size = [b-a for a, b in zip(lo, hi)]
    if any(not 0 < s <= 220 for s in size):
        raise ValueError("Solid outside the selected AD5M build volume")
    points = [tuple(p[i] - (hi[i]+lo[i])/2 for i in range(3)) for p in vertices]
    return points, faces, size


def _preview(points, faces, side, top=False, pick=False):
    # Orthographic silhouette from this actual mesh, with transparent background.
    xy = [(x, -y) if top else (x-y, .42*(x+y)-z) for x,y,z in points]
    factor = (side*.45)/max(abs(a) for pair in xy for a in pair)
    pixels = [(x*factor + side/2, y*factor + side/2) for x,y in xy]
    rows = [bytearray(1+4*side) for _ in range(side)]
    color = bytes((1,0,0,255) if pick else (218,78,37,255))
    budget = 3000000
    for face in faces:
        a,b,c = sorted((pixels[i] for i in face), key=lambda p:p[1])
        for u,v in ((a,b),(b,c)):
            for y in range(math.ceil(u[1]-.5), math.ceil(v[1]-.5)):
                budget -= 1
                if budget < 0:
                    raise ValueError("Plate preview exceeds raster budget")
                x1 = a[0]+(y+.5-a[1])*(c[0]-a[0])/(c[1]-a[1])
                x2 = u[0]+(y+.5-u[1])*(v[0]-u[0])/(v[1]-u[1])
                left, right = sorted((round(x1), round(x2)))
                rows[y][1+left*4:1+right*4] = color*(right-left)

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind+body))

    header = struct.pack(">IIBBBBB", side, side, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR", header) +
            chunk(b"IDAT", zlib.compress(b"".join(rows)))+chunk(b"IEND", b""))


def _seed(stl, settings, path):
    if stl.stat().st_size > 10000084:
        raise ValueError("Native STL too large for local 3MF staging")
    points, faces, size = _mesh(stl.read_bytes())
    v = "".join('<vertex x="%.9g" y="%.9g" z="%.9g"/>' % p for p in points)
    f = "".join('<triangle v1="%d" v2="%d" v3="%d"/>' % t for t in faces)
    core = 'http://schemas.microsoft.com/3dmanufacturing/core/2015/02'
    prod = 'http://schemas.microsoft.com/3dmanufacturing/production/2015/06'
    ext = 'http://schemas.bambulab.com/package/2021'
    rel = 'http://schemas.openxmlformats.org/package/2006/relationships'
    model = 'http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel'
    stem = '/3D/Objects/solid.model'
    start = (f'<model unit="millimeter" xml:lang="en-US" xmlns="{core}" xmlns:BambuStudio="{ext}" '
             f'xmlns:p="{prod}" requiredextensions="p">')
    identity = "1 0 0 0 1 0 0 0 1 0 0 "
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as ar:
        ar.writestr("[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
            '<Default Extension="png" ContentType="image/png"/></Types>')
        ar.writestr("_rels/.rels", f'<Relationships xmlns="{rel}">'
            f'<Relationship Target="/3D/3dmodel.model" Id="rel-1" Type="{model}"/>'
            f'<Relationship Target="/Metadata/plate_1.png" Id="rel-2" Type="{rel}/metadata/thumbnail"/>'
            '</Relationships>')
        ar.writestr("3D/_rels/3dmodel.model.rels", f'<Relationships xmlns="{rel}">'
            f'<Relationship Target="{stem}" Id="rel-1" Type="{model}"/></Relationships>')
        ar.writestr(stem[1:], start+'<metadata name="BambuStudio:3mfVersion">1</metadata>'
            f'<resources><object id="1" p:UUID="{uuid.uuid4()}" type="model"><mesh><vertices>{v}</vertices>'
            f'<triangles>{f}</triangles></mesh></object></resources><build/></model>')
        ar.writestr("3D/3dmodel.model", start+
            '<metadata name="Application">Slyto</metadata><metadata name="OrcaSlicer">2.4.2</metadata>'
            '<metadata name="BambuStudio:3mfVersion">1</metadata>'
            '<metadata name="Thumbnail_Middle">/Metadata/plate_1.png</metadata>'
            '<metadata name="Thumbnail_Small">/Metadata/plate_1_small.png</metadata>'
            f'<resources><object id="2" p:UUID="{uuid.uuid4()}" type="model"><components>'
            f'<component p:path="{stem}" objectid="1" p:UUID="{uuid.uuid4()}" transform="{identity}0"/>'
            f'</components></object></resources><build p:UUID="{uuid.uuid4()}">'
            f'<item objectid="2" p:UUID="{uuid.uuid4()}" transform="{identity}{size[2]/2:.9g}" '
            'printable="1" auto_drop="1"/></build></model>')
        ar.writestr("Metadata/project_settings.config", settings)
        ar.writestr("Metadata/model_settings.config",
            '<config><object id="2"><metadata key="name" value="solid.stl"/><metadata key="extruder" value="1"/>'
            '<part id="1" subtype="normal_part"><metadata key="name" value="solid.stl"/>'
            '<metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/></part></object>'
            '<plate><metadata key="plater_id" value="1"/><metadata key="plater_name" value=""/>'
            '<metadata key="locked" value="false"/><metadata key="filament_maps" value="1"/>'
            '<metadata key="thumbnail_file" value="Metadata/plate_1.png"/>'
            '<metadata key="thumbnail_no_light_file" value="Metadata/plate_no_light_1.png"/>'
            '<metadata key="top_file" value="Metadata/top_1.png"/><metadata key="pick_file" value="Metadata/pick_1.png"/>'
            '<model_instance><metadata key="object_id" value="2"/><metadata key="instance_id" value="0"/>'
            '<metadata key="identify_id" value="1"/></model_instance></plate></config>')
        plate = _preview(points, faces, 512)
        ar.writestr("Metadata/plate_1.png", plate)
        ar.writestr("Metadata/plate_1_small.png", _preview(points, faces, 128))
        ar.writestr("Metadata/plate_no_light_1.png", plate)
        ar.writestr("Metadata/top_1.png", _preview(points, faces, 512, top=True))
        ar.writestr("Metadata/pick_1.png", _preview(points, faces, 512, top=True, pick=True))
    return size, len(faces)


def project(target, source, output, operations, workspace, expected=None):
    """Flash handles transforms, profile export and both project writes."""
    from .stl_compat import stage
    source, output, root = native._validate_paths(target, source, output, workspace)
    operations = native._validate_operations(operations, "orca")
    if (target["name"], target["version"]) != ("Flash Studio Desktop", "1.7.26") or source.suffix.lower() != ".stl":
        raise ValueError("Requires Flash Studio 1.7.26 and one STL")
    if not target.get("profile_path") or len(target.get("native_filaments", [])) != 1:
        raise ValueError("Select an explicit single-filament AD5M profile")
    if set(operations) - {"scale", "rotate_deg", "ensure_on_bed"} or any(a % 90 for a in operations.get("rotate_deg", [])):
        raise ValueError("Flash mesh import supports scaling and quarter turns only")
    if expected is not None and (len(expected) != 3 or not all(math.isfinite(n) and n > 0 for n in expected)):
        raise ValueError("Expect three positive dimensions")
    folder = root / "native-evidence" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    paths = [source, Path(target["profile_path"]), Path(target["path"])]
    paths += [Path(p) for p in (*target["native_settings"], *target["native_filaments"])]
    hashes = {p: native._sha256(p) for p in paths}
    staged, info = stage(source, folder)
    mesh_path = folder / "transformed.stl"
    mesh = transform_mesh_copy(target, staged, mesh_path,
                               {k:v for k,v in operations.items() if k != "ensure_on_bed"}, root)
    if mesh.get("status") != "verified" or not mesh.get("requested_effects_verified"):
        raise ValueError("Flash STL verification failed: " + str(mesh.get("error", "unverified transform")))
    dims = mesh["effect_verification"]["expected_dimensions_mm"]
    if expected is not None and not all(math.isclose(a,b,abs_tol=.001) for a,b in zip(dims,expected)):
        raise ValueError("Flash mesh differs from expected dimensions")
    settings_path = folder / "effective.json"
    probe = export_settings(target, staged, settings_path, root)
    if probe.get("status") != "verified" or not probe.get("input_unchanged"):
        raise ValueError("Flash profile export failed")
    raw = settings_path.read_bytes()
    settings = json.loads(raw)
    if (settings.get("printer_model") != "Flashforge Adventurer 5M" or settings.get("nozzle_diameter") != ["0.4"]
            or settings.get("printable_area") != ["-110x-110", "110x-110", "110x110", "-110x110"]
            or settings.get("printable_height") != "220" or settings.get("post_process")
            or len(settings.get("filament_settings_id", [])) != 1):
        raise ValueError("Requires the original AD5M 0.4 mm bed and one material without scripts")
    seed = folder / "plate.3mf"
    _, count = _seed(mesh_path, raw, seed)
    if count != mesh["readback"]["info"]["objects"][0]["facets"]:
        raise ValueError("Staged triangle count changed")
    final = folder / "native-project.3mf"
    result = native.run_native(target, seed, final, {}, root, geometry_reader=inspect_3mf)
    if result.get("status") != "verified" or not result.get("input_unchanged"):
        raise ValueError("Flash native project round trip failed: " + str(result.get("error")))
    for item in (result["artifact"], result["readback"]["artifact"]):
        g = item["geometry"]
        if (g["triangles"] != count or g["instance_count"] != 1 or g["gcode_embedded"]
                or abs(g["bbox_mm"]["min"][2]) > .001
                or not all(math.isclose(a,b,abs_tol=.001) for a,b in zip(g["dimensions_mm"], dims))):
            raise ValueError("Flash changed dimensions, placement or mesh count")
        with zipfile.ZipFile(item["path"]) as ar:
            saved = json.loads(ar.read("Metadata/project_settings.config"))
        delta = {k for k in settings.keys() | saved.keys() if k not in settings or k not in saved or saved[k] != settings[k]}
        if delta - {"version", "different_settings_to_system"}:
            raise ValueError("Flash changed project settings: " + ", ".join(sorted(delta)[:8]))
    if (any(native._sha256(p) != h for p,h in hashes.items()) or (info and native._sha256(staged) != info["sha256"])
            or native._sha256(mesh_path) != mesh["artifact"]["sha256"] or native._sha256(final) != result["artifact"]["sha256"]):
        raise ValueError("Inputs or staged output changed during Flash import")
    geom = result["artifact"]["geometry"]
    output.parent.mkdir(parents=True, exist_ok=True)
    result.update(artifact={**result["artifact"], **_publish(final, output), "geometry": geom}, input={"path":str(source), "sha256":hashes[source]},
                  method="flash_native_mesh_and_project_roundtrip", requested_operations=operations, printer_sent=False,
                  stl_staging=info, native_mesh_receipt=mesh["receipt_path"], staged_plate=result["input"],
                  profile_unchanged=True, profile_settings_verified=True, requested_effects_verified=True,
                  requested_effect_check={"passed":True, "expected_dimensions_mm":dims, "actual_dimensions_mm":geom["dimensions_mm"]})
    return result
