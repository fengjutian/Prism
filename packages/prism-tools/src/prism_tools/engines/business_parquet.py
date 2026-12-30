import io
import json

import pyarrow as pa
import pyarrow.parquet as pq

from .insights import table


def convert(body):
    if body.startswith(b"PAR1"):
        source = pq.ParquetFile(io.BytesIO(body))
        meta = source.metadata
        if (
            meta.num_rows > 50000
            or meta.num_rows * meta.num_columns > 500000
            or sum(meta.row_group(i).total_byte_size for i in range(meta.num_row_groups)) > 16 * 1024**2
        ):
            raise ValueError("Parquet exceeds analysis limits")
        rows = source.read().to_pylist()
        return "json", json.dumps(rows, ensure_ascii=False, allow_nan=False, default=str).encode()
    if len(body) > 1024**2:
        raise ValueError("Expected up to 1 MiB")
    rows = table(body.decode("utf-8-sig"))
    keys = dict.fromkeys(k for r in rows for k in r)
    if len(keys) * len(rows) > 500000:
        raise ValueError("Too many cells")
    stream = io.BytesIO()
    pq.write_table(pa.table({k: [r.get(k) for r in rows] for k in keys}), stream)
    return "parquet", stream.getvalue()
