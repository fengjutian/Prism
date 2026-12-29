import codecs


def encoding(body):
    for bom, codec in [
        (codecs.BOM_UTF32_LE, "utf-32"),
        (codecs.BOM_UTF32_BE, "utf-32"),
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16"),
        (codecs.BOM_UTF16_BE, "utf-16"),
    ]:
        if body.startswith(bom):
            return codec
    try:
        body.decode()
        return "utf-8"
    except UnicodeDecodeError:
        return None
