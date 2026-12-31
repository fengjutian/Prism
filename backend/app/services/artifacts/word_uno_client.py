"""Run only with LibreOffice's bundled Python, outside the API interpreter."""

import sys
import time
from pathlib import Path

import uno


def prop(name, value):
    item = uno.createUnoStruct("com.sun.star.beans.PropertyValue")
    item.Name = name
    item.Value = value
    return item


def convert(pipe, source):
    local = uno.getComponentContext()
    resolver = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
    deadline = time.monotonic() + 8
    while True:
        try:
            ctx = resolver.resolve(f"uno:pipe,name={pipe};urp;StarOffice.ComponentContext")
            break
        except Exception:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.08)
    desktop = ctx.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", ctx)
    doc = desktop.loadComponentFromURL(
        source.as_uri(),
        "_blank",
        0,
        (
            prop("Hidden", True),
            prop("ReadOnly", True),
            prop("MacroExecutionMode", 0),
            prop("UpdateDocMode", 0),
            prop("PickListEntry", False),
        ),
    )
    try:
        doc.storeToURL(source.with_suffix(".pdf").as_uri(), (prop("FilterName", "writer_pdf_Export"),))
    finally:
        doc.close(True)


if __name__ == "__main__":
    convert(sys.argv[1], Path(sys.argv[2]).resolve())
