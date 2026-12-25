from datetime import UTC, datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from uuid import uuid4
from xml.etree import ElementTree as ET

from icalendar import Calendar, Event

from app.services.tooling.office import local_zip


def mail(op, a, inputs):
    if op == "draft":
        msg = EmailMessage(policy=policy.SMTP)
        msg["X-Unsent"] = "1"
        msg["To"] = a["recipient"]
        msg["Subject"] = a["subject"]
        msg.set_content(a["text"])
        return "eml", msg.as_bytes()
    msg = BytesParser(policy=policy.default).parsebytes(inputs[0])
    if op == "read":
        body = msg.get_body(preferencelist=("plain",))
        return {
            "subject": str(msg.get("Subject", ""))[:512],
            "sender": str(msg.get("From", ""))[:512],
            "recipient": str(msg.get("To", ""))[:512],
            "text": body.get_content()[:32000] if body else "",
        }
    files = {}
    for i, p in enumerate(msg.iter_attachments(), 1):
        name = p.get_filename() or f"attachment-{i}.bin"
        if i > 100 or len(name) > 240 or name in files or "/" in name or "\\" in name or p.is_multipart():
            raise ValueError
        files[name] = p.get_payload(decode=True) or b""
    if op == "attachments":
        return {"attachments": [{"name": n, "bytes": len(b)} for n, b in files.items()]}
    if not files:
        raise ValueError
    local_zip._validate(files)
    return "zip", local_zip._pack(files)[0][1]


def _utc(dt):
    if not isinstance(dt, datetime) or dt.utcoffset() is None:
        raise ValueError
    return dt.astimezone(UTC)


def calendar(op, a, inputs):
    cal = Calendar()
    cal.add("prodid", "-//Prism//Local//EN")
    cal.add("version", "2.0")
    if op == "create":
        start, end = (_utc(datetime.fromisoformat(a[k])) for k in ("start", "end"))
        if end <= start:
            raise ValueError
        event = Event()
        for k, v in {
            "uid": str(uuid4()),
            "dtstamp": datetime.now(UTC),
            "summary": a["title"],
            "location": a["location"],
            "dtstart": start,
            "dtend": end,
        }.items():
            event.add(k, v)
        cal.add_component(event)
        return "ics", cal.to_ical()
    events = {}
    for data in inputs:
        for event in Calendar.from_ical(data).walk("VEVENT"):
            uid = str(event["uid"])
            if len(uid) > 255 or len(events) >= 500 or "RECURRENCE-ID" in event:
                raise ValueError
            if uid not in events or int(event.get("sequence", 0)) > int(events[uid].get("sequence", 0)):
                events[uid] = event
    rows = []
    intervals = []
    for uid, event in events.items():
        start = event.decoded("dtstart")
        end = event.decoded("dtend", None)
        if op == "read":
            rows.append(
                {
                    "uid": uid,
                    "title": str(event.get("summary", ""))[:256],
                    "start": start.isoformat(),
                    "end": end.isoformat() if end else None,
                    "recurring": "rrule" in event or "rdate" in event,
                }
            )
            continue
        if "rrule" in event or "rdate" in event:
            raise ValueError
        start, end = _utc(start), _utc(end)
        if end <= start:
            raise ValueError
        if op == "merge":
            copy = Event()
            for key in ("uid", "summary", "location", "description", "sequence", "dtstamp", "status", "transp"):
                if key in event:
                    copy[key] = event[key]
            copy.add("dtstart", start)
            copy.add("dtend", end)
            cal.add_component(copy)
        elif event.get("status") != "CANCELLED" and event.get("transp") != "TRANSPARENT":
            intervals.append((start, end, uid))
    if op == "merge":
        return "ics", cal.to_ical()
    if op == "read":
        return {"events": rows}
    intervals.sort()
    for i, (_, end, uid) in enumerate(intervals):
        for other, _, key in intervals[i + 1 :]:
            if other >= end:
                break
            rows.append([uid, key])
            if len(rows) > 100:
                return {"conflicts": rows[:100], "truncated": True}
    return {"conflicts": rows, "truncated": False}


def _drawio(steps):
    doc = ET.Element("mxfile")
    graph = ET.SubElement(ET.SubElement(doc, "diagram", name="Flow"), "mxGraphModel")
    root = ET.SubElement(graph, "root")
    ET.SubElement(root, "mxCell", id="0")
    ET.SubElement(root, "mxCell", id="1", parent="0")
    for i, label in enumerate(steps, 2):
        node = ET.SubElement(
            root,
            "mxCell",
            id=str(i),
            value=label,
            vertex="1",
            parent="1",
            style="rounded=1;html=0;whiteSpace=wrap;",
        )
        ET.SubElement(
            node, "mxGeometry", {"as": "geometry"}, x="40", y=str(120 * (i - 2)), width="320", height="90"
        )
        if i > 2:
            edge = ET.SubElement(
                root, "mxCell", id=f"e{i}", edge="1", parent="1", source=str(i - 1), target=str(i)
            )
            ET.SubElement(edge, "mxGeometry", {"as": "geometry"}, relative="1")
    return "drawio", ET.tostring(doc, encoding="utf-8")


def diagram(op, a, inputs):
    if op == "drawio":
        return _drawio(a["steps"])
    seq = op == "sequence"
    mind = op == "mindmap"
    labels = a["actors"] if seq else a["steps"]
    w = max(200, max(map(len, labels)) * 16 + 40)
    if seq:
        w = max(w, max(len(m["text"]) for m in a["messages"]) * 16 + 40)
    offset = max(220, len(a["title"]) * 16 + 60) if mind else 0
    width = w * len(labels) if seq else w + offset
    height = 90 * (len(a["messages"]) + 1 if seq else len(labels))
    svg = ET.Element(
        "svg",
        xmlns="http://www.w3.org/2000/svg",
        viewBox=f"0 0 {width} {height}",
        width=str(width),
        height=str(height),
    )
    marker = ET.SubElement(
        ET.SubElement(svg, "defs"),
        "marker",
        id="arrow",
        markerWidth="8",
        markerHeight="8",
        refX="7",
        refY="4",
        orient="auto",
    )
    ET.SubElement(marker, "path", d="M0 0 L8 4 L0 8 Z", fill="#246897")

    def line(x, y, u, v, arrow=True):
        ET.SubElement(
            svg,
            "line",
            {"marker-end": "url(#arrow)" if arrow else "none"},
            x1=str(x),
            x2=str(u),
            y1=str(y),
            y2=str(v),
            stroke="#246897",
        )

    def label(x, y, value, size=0):
        if size:
            ET.SubElement(
                svg,
                "rect",
                x=str(x - size / 2),
                y=str(y - 22),
                width=str(size),
                height="44",
                rx="9",
                fill="#e0f2fe",
                stroke="#246897",
            )
        ET.SubElement(
            svg,
            "text",
            {"text-anchor": "middle", "font-family": "sans-serif", "font-size": "15"},
            x=str(x),
            y=str(y + 5),
            fill="#123652",
        ).text = value

    if mind:
        label(offset / 2, height / 2, a["title"], offset - 40)
    for i, item in enumerate(labels):
        x = (i + 0.5) * w if seq else offset + w / 2
        y = 45 if seq else i * 90 + 45
        if seq:
            line(x, 67, x, height - 5, False)
        elif mind:
            line(offset - 20, height / 2, offset + 10, y)
        elif i:
            line(x, y - 68, x, y - 22)
        label(x, y, item, w - 20)
    if seq:
        for i, m in enumerate(a["messages"]):
            x, u = ((labels.index(m[k]) + 0.5) * w for k in ("sender", "receiver"))
            if x == u:
                raise ValueError
            y = 125 + 90 * i
            line(x, y, u, y)
            label((x + u) / 2, y - 16, m["text"])
    data = ET.tostring(svg, encoding="utf-8")
    ET.fromstring(data)
    return "svg", data
