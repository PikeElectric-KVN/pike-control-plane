"""Convert IKE Office collections into the job shape `ike_proxy` returns.

Poles, span wires and points-of-attachment, flattened for the PoleMeasure
section that reads it through `Pike.fetch()`.
"""
from __future__ import annotations

import math
from typing import Any

_BY_NAME = {
    "telco_pole": "Telco Pole #",
    "condition": "Pole Condition",
    "grounded": "Pole Grounded",
    "work_type": "Work Type",
}


def m_to_ft(metres: Any) -> float | None:
    try:
        return round(float(metres) / 0.3048, 2)
    except (TypeError, ValueError):
        return None


def m_to_ftin(metres: Any) -> str:
    try:
        total_in = float(metres) / 0.0254
    except (TypeError, ValueError):
        return ""
    feet, inches = divmod(round(total_in), 12)
    if inches == 0:
        return f"{feet}'"
    return f"{feet}' {inches}\""


def rad_to_deg(value: Any) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return ""
    deg = v if v > 2 * math.pi + 0.01 else math.degrees(v)
    return f"{deg % 360:.2f}"


def field_text(field: dict[str, Any]) -> str:
    v = field.get("value")
    ftype = field.get("type")
    if v is None or v == "" or v == []:
        return ""
    if ftype == "nestedlist" and isinstance(v, list):
        return " > ".join(str(x.get("value")) for x in v
                          if isinstance(x, dict) and x.get("value") not in (None, ""))
    if ftype == "selectlist" and isinstance(v, dict):
        return str(v.get("title") or v.get("value") or "")
    if ftype == "yesno":
        return "Yes" if v is True else ("No" if v is False else "")
    if ftype == "height":
        return m_to_ftin(v)
    if ftype == "vector" and isinstance(v, dict):
        dist = m_to_ftin(v.get("distance"))
        bearing = rad_to_deg(v.get("bearing"))
        return f"{dist} at {bearing}°" if dist and bearing else dist
    if ftype == "anchor" and isinstance(v, dict):
        dist = m_to_ftin(v.get("horizontal") if v.get("horizontal") is not None
                         else v.get("distance"))
        bearing = rad_to_deg(v.get("bearing")) if v.get("bearing") is not None else ""
        return f"{dist} at {bearing}°" if dist and bearing else dist
    if ftype == "location" and isinstance(v, dict):
        return f"{v.get('latitude')}, {v.get('longitude')}"
    if isinstance(v, (int, float)):
        return f"{v:g}"
    if isinstance(v, str):
        return v
    return ""


def _index(fields: list[dict] | None) -> tuple[dict[str, dict], dict[str, dict]]:
    by_key, by_name = {}, {}
    for f in fields or []:
        if isinstance(f, dict):
            if f.get("field"):
                by_key[f["field"]] = f
            if f.get("name"):
                by_name[f["name"]] = f
    return by_key, by_name


class _Fields:
    def __init__(self, fields: list[dict] | None) -> None:
        self.by_key, self.by_name = _index(fields)

    def text(self, key: str) -> str:
        f = self.by_key.get(key)
        return field_text(f) if f else ""

    def named(self, name: str) -> str:
        f = self.by_name.get(name)
        return field_text(f) if f else ""

    def raw(self, key: str) -> Any:
        return (self.by_key.get(key) or {}).get("value")

    def subforms(self, key: str) -> list[dict]:
        v = self.raw(key)
        return [e for e in v if isinstance(e, dict)] if isinstance(v, list) else []


def _photos(col: dict[str, Any], fields: "_Fields") -> list[dict[str, Any]]:
    captures = {c["id"]: c for c in (col.get("captures") or [])
                if isinstance(c, dict) and c.get("id")}
    if not captures:
        return []
    role_of: dict[str, str] = {}
    order: list[str] = []
    for f in col.get("fields") or []:
        if not isinstance(f, dict) or f.get("type") not in ("image", "truesizecapture"):
            continue
        for cid in f.get("value") or []:
            if isinstance(cid, str) and cid in captures:
                role_of.setdefault(cid, f.get("name") or "Photo")
                if cid not in order:
                    order.append(cid)
    order += [cid for cid in captures if cid not in order]
    photos = []
    for cid in order:
        cap = captures[cid]
        photos.append({
            "id": cid,
            "role": role_of.get(cid, "Photo"),
            "collected_at": cap.get("collectedAt") or cap.get("createdAt") or "",
            "resolution": cap.get("resolution") or "",
            "has_full": bool(cap.get("imageUrl")),
            "markers": [],
        })
    return photos


def _seq_sort_key(pole: dict[str, Any]) -> tuple[int, float, str]:
    raw = str(pole.get("_sequence") or pole.get("name") or "")
    try:
        return (0, float(raw), "")
    except ValueError:
        return (1, 0.0, raw)


def convert(collections: list[dict], job_name: str = "") -> dict[str, Any]:
    poles: list[dict] = []
    spans: list[dict] = []
    attachments: list[dict] = []
    anchors: list[dict] = []

    for col in collections:
        if not isinstance(col, dict):
            continue
        f = _Fields(col.get("fields"))

        sequence = f.text("sequence")
        pole_name = sequence or f.text("poleID") or str(col.get("id") or "")
        loc = f.raw("geographicCoordinate") or {}
        if not isinstance(loc, dict):
            loc = {}
        lat, lon = loc.get("latitude"), loc.get("longitude")

        poles.append({
            "name": pole_name,
            "telco_pole": f.named(_BY_NAME["telco_pole"]),
            "id": f.text("poleID"),
            "status": f.text("status"),
            "condition": f.named(_BY_NAME["condition"]),
            "grounded": f.named(_BY_NAME["grounded"]),
            "type": f.text("poleType"),
            "tip": f.text("agl"),
            "street": f.text("streetAddress"),
            "work_type": f.named(_BY_NAME["work_type"]),
            "altitude": m_to_ftin(loc.get("altitude")),
            "accuracy": m_to_ftin(loc.get("accuracy")),
            "lat": round(float(lat), 6) if isinstance(lat, (int, float)) else "",
            "lon": round(float(lon), 6) if isinstance(lon, (int, float)) else "",
            "_sequence": sequence,
            "_collection_id": col.get("id", ""),
            "photos": _photos(col, f),
        })

        for entry in f.subforms("span"):
            sf = _Fields(entry.get("fields"))
            span_type = sf.text("spanType")
            spans.append({
                "pole": pole_name,
                "type": span_type,
                "length_bearing": sf.text("spanLength"),
                "environment": sf.text("spanEnvironment"),
            })
            for wire in sf.subforms("spanWire"):
                wf = _Fields(wire.get("fields"))
                usage = wf.named("Usage Group")
                attachments.append({
                    "pole": pole_name,
                    "span": span_type,
                    "wire": usage,
                    "usage": usage,
                    "attach_height": wf.text("spanWireAttachmentHeight"),
                    "attach_height_ft": m_to_ft(wf.raw("spanWireAttachmentHeight")),
                    "mid_span": wf.text("spanWireMidSpanHeight"),
                })

        for entry in f.subforms("anchor"):
            af = _Fields(entry.get("fields"))
            owner = af.text("anchorOwner")
            lead = af.text("anchorLeadLength")
            guys = af.subforms("anchorGuy")
            if not guys:
                anchors.append({"pole": pole_name, "owner": owner, "lead": lead,
                                "guy": "", "size": "", "utility_owned": "",
                                "attach_height": ""})
            for guy in guys:
                gf = _Fields(guy.get("fields"))
                size = gf.text("anchorGuySize")
                anchors.append({
                    "pole": pole_name, "owner": owner, "lead": lead,
                    "guy": size, "size": size,
                    "utility_owned": gf.named("Utility Owned"),
                    "attach_height": gf.text("anchorGuyAttachmentHeight"),
                    "attach_height_ft": m_to_ft(gf.raw("anchorGuyAttachmentHeight")),
                })

        for entry in f.subforms("equipment"):
            ef = _Fields(entry.get("fields"))
            kind = ef.text("equipmentType")
            owner = ef.named("Owner")
            label = " ".join(x for x in (owner, kind) if x)
            attachments.append({
                "pole": pole_name,
                "span": "",
                "wire": label,
                "usage": label,
                "attach_height": ef.text("equipmentAttachmentHeight"),
                "attach_height_ft": m_to_ft(ef.raw("equipmentAttachmentHeight")),
                "mid_span": "",
            })

    poles.sort(key=_seq_sort_key)
    _attach_by_pole: dict[str, list] = {}
    for a in attachments:
        _attach_by_pole.setdefault(a["pole"], []).append(a)
    for a in anchors:
        _attach_by_pole.setdefault(a["pole"], []).append({**a, "usage": a.get("guy") or "anchor"})
    for p in poles:
        p["attachments"] = _attach_by_pole.get(p["name"], [])

    return {
        "job_name": job_name,
        "poles": poles, "spans": spans,
        "attachments": attachments, "anchors": anchors,
        "n_poles": len(poles), "n_spans": len(spans),
        "n_attachments": len(attachments), "n_anchors": len(anchors),
        "n_photos": sum(len(p["photos"]) for p in poles),
    }
