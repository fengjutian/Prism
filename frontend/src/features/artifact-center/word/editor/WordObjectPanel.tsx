import {Button, FilePicker, Modal, Select} from "@prism/ui";
import {useEffect, useState, useRef} from "react";
import {usePreferences} from "../../../../preferences/Preferences";
import type {inspectObjects, ObjectAction, TableAction} from "../document/wordObjects";

export function Preview({
  blob,
  width,
  description,
}: {
  blob: Blob;
  width?: number;
  description?: string | null;
}) {
  const [url, setUrl] = useState("");
  const {t} = usePreferences();
  useEffect(() => {
    const src = URL.createObjectURL(blob);
    setUrl(src);
    return () => URL.revokeObjectURL(src);
  }, [blob]);
  return url ? (
    <img
      src={url}
      alt={description || t("原图")}
      style={
        width === undefined
          ? {width: 90, height: 64, objectFit: "contain"}
          : {width: width + "%", height: "auto", verticalAlign: "middle"}
      }
    />
  ) : null;
}

export function WordObjects({
  objects,
  busy,
  apply,
}: {
  objects: ReturnType<typeof inspectObjects>;
  busy: boolean;
  apply: (action: ObjectAction) => void;
}) {
  const {t} = usePreferences();
  const [table, setTable] = useState(0);
  const [row, setRow] = useState(0);
  const [col, setCol] = useState(0);
  const [pending, setPending] = useState<TableAction>();
  const [error, setError] = useState(false);
  const [reading, setReading] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const current = objects.tables[table];
  const locked = busy || reading;
  const available = useRef(false);
  useEffect(() => {
    available.current = !busy;
    return () => {
      available.current = false;
    };
  }, [busy]);
  if (!objects.tables.length && !objects.pictures.length) return null;
  async function replace(index: number, file: File) {
    setReading(true);
    setError(false);
    try {
      if (file.size > 8 * 1024 * 1024 || file.type !== objects.pictures[index].blob.type) throw new Error();
      const image = await createImageBitmap(file);
      const {width, height} = image;
      image.close();
      if (!width || !height || width * height > 40000000) throw new Error();
      const bytes = new Uint8Array(await file.arrayBuffer());
      if (available.current) apply({kind: "picture", file: bytes, width, height, index});
    } catch {
      setError(true);
    } finally {
      setReading(false);
    }
  }
  function change(kind: TableAction["kind"], remove: boolean) {
    const action = {kind, remove, table, at: kind === "row" ? row : col};
    if (remove) setPending(action);
    else apply(action);
  }
  return (
    <section>
      <Button aria-expanded={expanded} onClick={() => setExpanded((x) => !x)}>
        {t("表格结构与图片（{0} 张表，{1} 张图）", objects.tables.length, objects.pictures.length)}
      </Button>
      {expanded && (
        <div style={{display: "grid", gap: 10, paddingBlock: 10}}>
          {current && (
            <>
              <Select
                aria-label={t("选择表格")}
                disabled={locked}
                value={table}
                onChange={(n) => {
                  setTable(n);
                  setCol(0);
                  setRow(0);
                }}
                options={objects.tables.map((a, i) => ({
                  value: i,
                  label: t("表 {0} · {1} 行 × {2} 列", i + 1, a.rows, a.columns),
                }))}
              />
              {current.locked ? (
                <small>{t("此表格含合并单元格或复杂结构，已锁定行列操作。")}</small>
              ) : (
                <>
                  <div className="ws-actions">
                    <Select
                      disabled={locked}
                      aria-label={t("选择行")}
                      value={row}
                      options={Array.from({length: current.rows}, (_, i) => ({
                        value: i,
                        label: t("第 {0} 行", i + 1),
                      }))}
                      onChange={setRow}
                    />
                    <Button disabled={locked} onClick={() => change("row", false)}>
                      {t("下方插入行")}
                    </Button>
                    <Button disabled={locked || current.rows < 2} onClick={() => change("row", true)}>
                      {t("删除行")}
                    </Button>
                  </div>
                  <div className="ws-actions">
                    <Select
                      disabled={locked}
                      aria-label={t("选择列")}
                      value={col}
                      options={Array.from({length: current.columns}, (_, i) => ({
                        value: i,
                        label: t("第 {0} 列", i + 1),
                      }))}
                      onChange={setCol}
                    />
                    <Button
                      disabled={locked || current.columns >= 63}
                      onClick={() => change("column", false)}
                    >
                      {t("右侧插入列")}
                    </Button>
                    <Button disabled={locked || current.columns < 2} onClick={() => change("column", true)}>
                      {t("删除列")}
                    </Button>
                  </div>
                </>
              )}
            </>
          )}
          {objects.pictures.map((pic, i) => (
            <div key={pic.path + i} className="ws-actions">
              <Preview blob={pic.blob} />
              {pic.locked ? (
                <small>{t("共享或裁剪图片，已锁定")}</small>
              ) : (
                <FilePicker
                  accept={pic.blob.type}
                  disabled={locked}
                  onFiles={(files) => {
                    if (files[0]) void replace(i, files[0]);
                  }}
                >
                  {t("替换图片（{0}）", pic.blob.type === "image/png" ? "PNG" : "JPEG")}
                </FilePicker>
              )}
            </div>
          ))}
          {error && <small role="alert">{t("请选择同格式、大小不超过 8 MB 的有效图片。")}</small>}
        </div>
      )}
      {pending && (
        <Modal
          open
          title={t("确认删除表格内容？")}
          okText={t("删除")}
          cancelText={t("取消")}
          onCancel={() => setPending(undefined)}
          onOk={() => {
            if (!locked) apply(pending);
            setPending(undefined);
          }}
        >
          {pending.kind === "row"
            ? t("删除表 {0} 的第 {1} 行及其内容。", table + 1, row + 1)
            : t("删除表 {0} 的第 {1} 列及其内容。", table + 1, col + 1)}
        </Modal>
      )}
    </section>
  );
}
