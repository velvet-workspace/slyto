"""Whole-facet and existing-subfacet saved-project paint controls for original Orca-family slicers.

Format reference: OrcaSlicer 04603d6ccdfbe0d5af827092e9c7c65ee98babec,
TriangleSelector.cpp::serialize, Model.cpp::FacetsAnnotation and bbs_3mf.cpp.
Independent implementation of the documented wire encoding; no upstream
handler code or runtime copied. Native per-version readback is authoritative.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import uuid
from xml.dom import minidom
from xml.etree import ElementTree as ET
import zipfile

from . import native_cli as native
from .geometry import inspect_3mf
from .model_edit import read_assembly_state
from .native_configure import _geometry_check
from .native_scoped_configure import _filament_slots, _json_member, _row_map, _project_diff, PROJECT_SETTINGS, PROFILE_FIELDS

NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
T = "{"+NS+"}"
CHANNELS = {"color": "paint_color", "support": "paint_supports", "seam": "paint_seam"}
HEX = re.compile(r"^[0-9A-F]+$")


def encode_whole_state(state):
    """Encode an unsplit leaf; state zero means remove the saved attribute."""
    if type(state) is not int or not 0 <= state <= 32:
        raise ValueError("Whole-face state must be an integer in 0..32")
    if state == 0:
        return ""
    if state < 3:
        return format(state*4, "X")
    if state <= 17:
        return format(state-3, "X")+"C"
    return format(state-18, "X")+"FC"


def _paint_tokens(value):
    """Yield serialized tokens in stream order, preserving every split header.

    Source-confirmed reverse child order: Orca 2.5.2 f92a7c065c5718b8ef1baac1cd704df2911238f4,
    TriangleSelector.cpp::serialize. Leaf ordinals are serialization order,
    not spatial positions. Existing extended-state dialect is retained.
    """
    if value in ("", None):
        value = "0"
    if not isinstance(value, str) or HEX.fullmatch(value) is None:
        raise ValueError("Invalid paint hex string")
    stream = value[::-1]
    codes = [int(x, 16) for x in stream]
    pending = 1
    i = 0
    while pending:
        start = i
        if i >= len(codes):
            raise ValueError("Truncated paint tree")
        code = codes[i]
        i += 1
        pending -= 1
        split, state = code & 3, code >> 2
        if split:
            if split != 3 and state == 3:
                raise ValueError("Invalid split side")
            pending += split+1
            yield stream[start:i], None
            continue
        if state == 3:
            if i >= len(codes):
                raise ValueError("Truncated extended state")
            state = codes[i]+3
            i += 1
            if state == 18:
                if i >= len(codes):
                    raise ValueError("Truncated high state")
                state = 18+codes[i]
                i += 1
        if state > 32:
            raise ValueError("Paint state exceeds documented maximum")
        yield stream[start:i], state
    if i != len(codes):
        raise ValueError("Trailing paint codes")


def decode_leaf_states(value):
    """Count leaves of a reversed-nibble tree. Does not reconstruct subfacet geometry."""
    leaves = Counter(state for _, state in _paint_tokens(value) if state is not None)
    return dict(sorted(leaves.items()))


def _validate_remap(mapping, limit):
    if not isinstance(mapping, dict) or not mapping or len(mapping) > 33:
        raise ValueError("Give a nonempty remap_states object")
    valid_keys = {str(i) for i in range(limit+1)}
    if any(not isinstance(k, str) or k not in valid_keys
           or type(v) is not int or not 0 <= v <= limit for k,v in mapping.items()):
        raise ValueError("Remap state outside existing palette or channel range")


def _remap_reference(value, mapping):
    out = []
    for token, state in _paint_tokens(value):
        if state is not None and str(state) in mapping:
            token = (encode_whole_state(mapping[str(state)]) or "0")[::-1]
        out.append(token)
    result = "".join(out)[::-1]
    return "" if result == "0" else result


def remap_leaf_states(value, mapping, limit=32):
    """Reference single-face remap, preserving split topology and leaf order."""
    _validate_remap(mapping, limit)
    return _remap_reference(value, mapping)


def remap_leaf_states_batch(values, mapping, limit=32):
    """Validate once; remap a homogeneous batch through the selected core."""
    _validate_remap(mapping, limit)
    from .rust_paint import remap_if_enabled
    accelerated = remap_if_enabled(values, mapping)
    if accelerated is not None:
        return accelerated
    return [_remap_reference(value, mapping) for value in values]


def _xml_bytes(archive, member):
    data = archive.read(member)
    # Native project model XML is UTF-8. Do not process DTD/entity definitions.
    if re.search(br"<!\s*(DOCTYPE|ENTITY)\b", data, re.I) or b"\x00" in data:
        raise ValueError("Unsupported model XML encoding or declaration")
    return data


def _read_resources(path):
    """Exact resource identity and ordered local mesh fingerprints; no logical-object guesses."""
    resources = {}
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError("Duplicate archive entries")
        for member in sorted(n for n in names if n.lower().endswith(".model")):
            root = ET.fromstring(_xml_bytes(archive, member))
            if root.tag != T+"model":
                raise ValueError("Unsupported model namespace")
            unit=root.get("unit","millimeter")
            if unit not in ("micron","millimeter","centimeter","inch","foot","meter"):
                raise ValueError("Unknown mesh unit")
            for obj in root.findall(T+"resources/"+T+"object"):
                mesh = obj.find(T+"mesh")
                if mesh is None:
                    continue
                identity = (member, obj.get("id"))
                if not identity[1] or identity in resources:
                    raise ValueError("Missing or repeated mesh-resource ID")
                vertices = []
                triangles = []
                paints = {}
                digest = hashlib.sha256()
                digest.update(unit.encode("ascii")+b"\0")
                for v in mesh.findall(T+"vertices/"+T+"vertex"):
                    xyz = tuple(float(v.attrib[k]) for k in ("x","y","z"))
                    if not all(math.isfinite(n) for n in xyz):
                        raise ValueError("Nonfinite mesh vertex")
                    vertices.append(xyz)
                    digest.update(b"v"+struct.pack(">ddd", *(0.0 if n==0 else n for n in xyz)))
                for i, face in enumerate(mesh.findall(T+"triangles/"+T+"triangle")):
                    ids = tuple(int(face.attrib[k]) for k in ("v1","v2","v3"))
                    if any(k < 0 or k >= len(vertices) for k in ids):
                        raise ValueError("Invalid mesh triangle indices")
                    triangles.append(ids)
                    digest.update(b"t"+struct.pack(">III", *ids))
                    def paint_attr(k):
                        name=k.rsplit("}",1)[-1]
                        return "paint" in name.lower() or name=="mmu_segmentation"
                    attrs = {k:v for k,v in face.attrib.items()
                             if paint_attr(k) and (k not in CHANNELS.values() or v not in ("","0"))}
                    other={k:v for k,v in face.attrib.items() if k not in ("v1","v2","v3") and not paint_attr(k)}
                    digest.update(json.dumps(other,sort_keys=True,separators=(",",":")).encode("utf-8")+b"\0")
                    if attrs:
                        paints[i] = attrs
                resources[identity] = {"vertices":vertices, "triangles":triangles, "paints":paints,
                                       "unit":unit, "mesh_sha256":digest.hexdigest()}
    if not resources:
        raise ValueError("No saved mesh resources")
    return resources


def _summary(key, mesh):
    channels = {}
    for attr in sorted({a for v in mesh["paints"].values() for a in v}):
        counts = Counter()
        faces = invalid = 0
        values = [value[attr] for value in mesh["paints"].values() if attr in value]
        faces = len(values)
        if attr in CHANNELS.values():
            from .rust_paint import summarize_if_enabled
            accelerated = summarize_if_enabled(values)
            if accelerated is not None:
                counts, invalid = accelerated
            else:
                for value in values:
                    try:
                        counts.update(decode_leaf_states(value))
                    except ValueError:
                        invalid += 1
        channels[attr] = {"painted_parent_faces":faces,
                          "decoded_leaf_state_counts":dict(counts) if attr in CHANNELS.values() else None,
                          "invalid_or_unrecognized_faces":invalid if attr in CHANNELS.values() else None}
    return {"model_part":key[0],"mesh_object_id":key[1],"mesh_sha256":mesh["mesh_sha256"],
            "unit":mesh["unit"],"vertex_count":len(mesh["vertices"]),"face_count":len(mesh["triangles"]),"channels":channels}


def inspect_paint(source, model_part=None, mesh_object_id=None, face_start=0, face_limit=100):
    source = Path(source).expanduser().resolve()
    initial = native._sha256(source)
    if type(face_start) is not int or face_start < 0 or type(face_limit) is not int or not 1 <= face_limit <= 1000:
        raise ValueError("face_start >= 0 and face_limit 1..1000 required")
    resources = _read_resources(source)
    if (model_part is None) != (mesh_object_id is None):
        raise ValueError("Specify both model_part and mesh_object_id to inspect faces")
    result = {"status":"ok", "scope":"saved_mesh_resource", "source_sha256":initial,
              "resources":[_summary(k,v) for k,v in resources.items()],
              "limitations":["Coordinates are local mesh coordinates; one resource can be instanced more than once.",
                             "Leaf counts are not surface areas or subdivision geometry. Decoder uses the pinned Orca wire format.",
                             "No claim of live GUI state. Whole-face edits replace existing subdivisions in that channel only."]}
    if model_part is not None:
        key = (model_part,mesh_object_id)
        if key not in resources:
            raise ValueError("Unknown mesh resource")
        mesh=resources[key]
        end=min(len(mesh["triangles"]),face_start+face_limit)
        result["faces"]=[{"face_index":i,"vertex_indices":list(mesh["triangles"][i]),
                           "vertices_local": [list(mesh["vertices"][j]) for j in mesh["triangles"][i]], "unit":mesh["unit"],
                           "paint":mesh["paints"].get(i,{})} for i in range(face_start,end)]
        result["next_face_start"]=end if end<len(mesh["triangles"]) else None
    if native._sha256(source)!=initial:
        raise ValueError("Source changed during inspection")
    return result


def _dom_children(node, name):
    return [child for child in node.childNodes if child.nodeType==child.ELEMENT_NODE
            and child.namespaceURI==NS and child.localName==name]


def _patch_member(raw, edits):
    # Keep existing namespace declarations, including requiredextensions prefixes.
    document=minidom.parseString(raw)
    applied=set()
    try:
        for resources in _dom_children(document.documentElement,"resources"):
            for obj in _dom_children(resources,"object"):
                oid=obj.getAttribute("id")
                if oid not in edits:
                    continue
                meshes=_dom_children(obj,"mesh")
                if len(meshes)!=1:
                    raise ValueError("Ambiguous mesh resource")
                groups=_dom_children(meshes[0],"triangles")
                if len(groups)!=1:
                    raise ValueError("Ambiguous triangle collection")
                faces=_dom_children(groups[0],"triangle")
                for (index,attribute),value in edits[oid].items():
                    face=faces[index]
                    if value:
                        face.setAttribute(attribute,value)
                    elif face.hasAttribute(attribute):
                        face.removeAttribute(attribute)
                applied.add(oid)
        if applied != set(edits):
            raise ValueError("Some requested mesh resources were not patched")
        return document.toxml(encoding="utf-8")
    finally:
        document.unlink()


def paint_project_copy(target,input3mf,output3mf,workspace,source_sha256,edits,*,timeout=120):
    if native._target_mode(target)!="orca" or Path(input3mf).suffix.lower()!=".3mf":
        raise native.NativeCliError("Saved paint editing requires an Orca-family 3MF")
    source,destination,root=native._validate_paths(target,input3mf,output3mf,workspace)
    original=native._sha256(source)
    if source_sha256 != original:
        raise native.NativeCliError("Source SHA256 does not match project_paint_inspect")
    if not isinstance(edits,list) or not edits:
        raise native.NativeCliError("Give at least one paint edit")
    run_dir=root/"native-paint-configurations"/uuid.uuid4().hex
    run_dir.mkdir(parents=True)
    staged=run_dir/"patched.3mf"
    receipt=run_dir/"receipt.json"
    remapping = any(isinstance(e,dict) and "remap_states" in e for e in edits)
    result={"status":"failed","method":"native_subfacet_state_remap_copy" if remapping else "native_whole_facet_paint_copy","scope":"saved_project_copy",
            "verification_scope":"native_reopen_exact_mesh_order_and_paint_readback",
            "target":{k:target[k] for k in ("id","name","path","version","family") if k in target},
            "input":{"path":str(source),"sha256":original},"output":str(destination),
            "requested_effects_verified":False,"gui_session_modified":False,"receipt_path":str(receipt),
            "evidence_directory":str(run_dir),
            "limitations":["Saved whole-face editing or remapping existing leaf states only; no brush subdivision creation, live GUI, or physical print.",
                           "Exact resource mesh identity and stored paint codes are verified; not a proof of generated toolpaths."]}
    try:
        before_state=read_assembly_state(source)
        before=_read_resources(source)
        patches={}
        expected={k:{i:dict(v) for i,v in m["paints"].items()} for k,m in before.items()}
        with zipfile.ZipFile(source) as archive:
            settings=_json_member(archive,PROJECT_SETTINGS)
            slot_count=len(_filament_slots(settings))
            for edit in edits:
                required={"model_part","mesh_object_id","mesh_sha256","channel","face_indices"}
                if not isinstance(edit,dict) or set(edit)-required not in ({"state"},{"remap_states"}) or not required <= set(edit):
                    raise ValueError("Each edit requires resource identity, mesh SHA256, channel, face_indices and exactly one of state or remap_states")
                key=(edit["model_part"],edit["mesh_object_id"])
                mesh=before.get(key)
                if mesh is None or edit["mesh_sha256"]!=mesh["mesh_sha256"]:
                    raise ValueError("Unknown or stale mesh resource")
                channel=edit["channel"]
                if channel not in CHANNELS:
                    raise ValueError("Unknown paint channel")
                attr=CHANNELS[channel]
                state=edit.get("state")
                limit=min(slot_count,32) if channel=="color" else 2
                if "state" in edit and (type(state) is not int or not 0<=state<=limit):
                    raise ValueError("State outside existing palette or channel range")
                indices=edit["face_indices"]
                if not isinstance(indices,list) or not indices or len(indices)>len(mesh["triangles"]):
                    raise ValueError("Give a nonempty array of unique face indices")
                patch=patches.setdefault(key[0],{}).setdefault(key[1],{})
                seen = set()
                for i in indices:
                    if (type(i) is not int or not 0<=i<len(mesh["triangles"])
                            or i in seen or (i,attr) in patch):
                        raise ValueError("Invalid or repeated face/channel edit")
                    seen.add(i)
                    # Do not overlay an alternate/unknown paint channel spelling.
                    if channel=="color" and "mmu_segmentation" in expected[key].get(i,{}):
                        raise ValueError("Alternate color annotation on this face; native compatibility unqualified")
                if "remap_states" in edit:
                    values = remap_leaf_states_batch(
                        [expected[key].get(i,{}).get(attr) for i in indices],
                        edit["remap_states"], limit)
                else:
                    values = [encode_whole_state(state)] * len(indices)
                for i, value in zip(indices, values):
                    patch[(i,attr)]=value
                    if value:
                        expected[key].setdefault(i,{})[attr]=value
                    else:
                        row=expected[key].get(i,{})
                        row.pop(attr,None)
                        if not row:
                            expected[key].pop(i,None)
            with zipfile.ZipFile(staged,"x") as out:
                out.comment=archive.comment
                for info in archive.infolist():
                    raw=archive.read(info)
                    if info.filename in patches:
                        raw=_patch_member(_xml_bytes(archive,info.filename),patches[info.filename])
                    out.writestr(info,raw)
        staged_resources=_read_resources(staged)
        if staged_resources.keys()!=before.keys() or any(
            staged_resources[k]["mesh_sha256"]!=before[k]["mesh_sha256"] or staged_resources[k]["paints"]!=expected[k]
            for k in before):
            raise ValueError("Patched resource differs from the requested annotation-only edit")
        native_target={k:v for k,v in target.items() if k not in PROFILE_FIELDS}
        saved=native.run_native(native_target,staged,destination,{},root,timeout=timeout,geometry_reader=inspect_3mf)
        result["native_copy"]=saved
        if saved.get("status")!="verified":
            raise ValueError("Original slicer did not verify the saved copy")
        after=_read_resources(destination)
        if before.keys()!=after.keys() or any(after[k]["mesh_sha256"]!=before[k]["mesh_sha256"] for k in before):
            raise ValueError("Native save changed mesh identity, units, vertices, face order or nonpaint face attributes; cannot certify paint mapping")
        mismatches=[k for k in expected if expected[k]!=after[k]["paints"]]
        if mismatches:
            result["paint_mismatch_resources"]=[list(k) for k in mismatches]
            raise ValueError("Native paint readback differs from requested annotation states")
        after_state=read_assembly_state(destination)
        result["geometry_check"]=_geometry_check(before_state["geometry"],after_state["geometry"])
        if result["geometry_check"]["status"]!="passed" or before_state["plates"]!=after_state["plates"]:
            raise ValueError("Native save changed geometry bounds/counts or plate layout")
        rows_a,rows_b=_row_map(before_state),_row_map(after_state)
        if rows_a.keys()!=rows_b.keys() or any(
            rows_a[k]["native_metadata"]!=rows_b[k]["native_metadata"] or rows_a[k]["height_ranges"]!=rows_b[k]["height_ranges"]
            for k in rows_a):
            raise ValueError("Native save changed object/part metadata or height ranges")
        diff=_project_diff(source,destination)
        result["project_metadata_diff"]=diff
        if diff["status"]!="preserved":
            raise ValueError("Native save normalized unrelated project settings; use a native-version source")
        if native._sha256(source)!=original:
            raise ValueError("Source changed during operation")
        result.update(status="verified",requested_effects_verified=True,native_reopen_verified=True,
                      source_unchanged=True,artifact=saved["artifact"],preserved_other_paint=True,
                      preserved_exact_mesh_order=True,
                      verified_resources=[_summary(k,v) for k,v in after.items()],
                      edited_face_channel_count=sum(len(v) for objects in patches.values() for v in objects.values()))
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,ET.ParseError,zipfile.BadZipFile) as error:
        result["error"]=str(error)
        if destination.exists():
            result["partial_output"]={"path":str(destination),"sha256":native._sha256(destination)}
    receipt.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return result
