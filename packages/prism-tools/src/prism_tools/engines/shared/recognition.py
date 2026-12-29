import threading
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


_lock = threading.Lock()


def blocks(data, engine=None):
    """Return bounded OCR blocks with stable text, confidence and pixel bounds.

    `engine` 是宿主要注的 OCR 引擎：宿主自己已经有一个引擎实例时传进来，
    免得同一台机器上再加载一份 ONNX 模型。没注入时用包内缓存的那份。
    """
    with _lock:
        result = (engine or _provider())(data)
    if result.txts is None:
        return []
    if len(result.txts) > 1000:
        raise ValueError
    rows = []
    for box, text, score in zip(result.boxes, result.txts, result.scores, strict=True):
        xs, ys = zip(*box, strict=True)
        rows.append(
            {
                "text": str(text)[:500],
                "score": float(score),
                "bounds": [int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))],
            }
        )
    return rows


def _line_groups(rows):
    """Group blocks by vertical overlap so line reconstruction tolerates uneven heights."""
    groups = []
    for block in sorted(rows, key=lambda row: (row["bounds"][1], row["bounds"][0])):
        top, bottom = block["bounds"][1], block["bounds"][3]
        target = None
        for group in groups:
            group_top = min(item["bounds"][1] for item in group)
            group_bottom = max(item["bounds"][3] for item in group)
            overlap = min(bottom, group_bottom) - max(top, group_top)
            shorter = min(bottom - top, group_bottom - group_top)
            if overlap > 0 and (shorter <= 0 or overlap / shorter >= 0.5):
                target = group
                break
        if target is None:
            groups.append([block])
        else:
            target.append(block)
    groups.sort(key=lambda group: min(item["bounds"][1] for item in group))
    return groups


def lines(rows):
    return [
        [block["text"] for block in sorted(group, key=lambda item: item["bounds"][0])]
        for group in _line_groups(rows)
    ]


def table(rows):
    """Rebuild rows and columns from OCR blocks whose horizontal extents overlap."""
    groups = _line_groups(rows)
    if not groups:
        return []
    items = [block for group in groups for block in group]
    parent = list(range(len(items)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for left in range(len(items)):
        a = items[left]["bounds"]
        for right in range(left + 1, len(items)):
            b = items[right]["bounds"]
            overlap = min(a[2], b[2]) - max(a[0], b[0])
            shorter = min(a[2] - a[0], b[2] - b[0])
            if overlap > 0 and (shorter <= 0 or overlap / shorter >= 0.5):
                parent[find(right)] = find(left)
    clusters = {}
    for index, item in enumerate(items):
        clusters.setdefault(find(index), []).append(item)
    columns = sorted(clusters.values(), key=lambda blocks: min(item["bounds"][0] for item in blocks))
    column_of = {id(block): index for index, blocks in enumerate(columns) for block in blocks}
    grid = []
    for group in groups:
        row = [""] * len(columns)
        for block in sorted(group, key=lambda item: item["bounds"][0]):
            column = column_of[id(block)]
            row[column] = f"{row[column]} {block['text']}".strip()
        grid.append(row)
    return grid
