from functools import lru_cache

try:
    from rapidocr import RapidOCR
except ImportError:
    RapidOCR = None


@lru_cache(maxsize=1)
def _provider():
    if RapidOCR is None:
        raise ImportError("Install prism-tools[ocr]")
    return RapidOCR()


def engine(data):
    return _provider()(data)


def text_from_image(data):
    return "\n".join(engine(data).txts or ())
