import {Button, FilePicker, Input, Textarea} from "@prism/ui";
import {useEffect, useRef, useState} from "react";
import {useLocation, useNavigate, useParams} from "react-router-dom";
import {fetchArtifactBlob} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {useAuth} from "../../../stores/auth";
import {useChat} from "../../../stores/chat";
import {useWorkspace} from "../../../stores/workspace";
import {useUi} from "../../../stores/ui";
import {installExpert, mindMapExpert} from "./expert";
import {MapCanvas, MapPreview} from "./MapCanvas";
import {LiveMap} from "./LiveMap";
import {Versions} from "./Versions";
import {TemplateCenter} from "./TemplateCenter";
import {OfficeTransfer} from "./OfficeTransfer";
import {ResearchPanel} from "./ResearchPanel";
import {NodeEvidence} from "./NodeEvidence";
import {withoutEvidence} from "./evidence";
import {importMap} from "./importMap";
import {blank, colors, detach, find, layouts, merge, parseMap, topic, type MapDoc, type Topic} from "./model";
import {exportMap} from "./export";
import "./mindmap.css";

type Draft = {doc: MapDoc; revision: string; documentKey: string};
function draft(doc: MapDoc, documentKey: string = crypto.randomUUID()): Draft {
  return {doc, revision: crypto.randomUUID(), documentKey};
}
function restore(key: string, title: string) {
  try {
    const saved = localStorage.getItem(key);
    if (saved) {
      const data = JSON.parse(saved);
      return {
        doc: parseMap(JSON.stringify(data.doc)),
        revision: data.revision as string,
        documentKey: typeof data.documentKey === "string" ? data.documentKey : crypto.randomUUID(),
      };
    }
  } catch {
    return null;
  }
  return draft(blank(title));
}

export default function MindMapStudio() {
  const key = useAuth((s) => s.me?.key_id);
  const {artifactId} = useParams();
  return key ? <Editor key={key} storage={`prism.mindmap.${key}`} artifactId={artifactId} /> : null;
}

function Editor({storage, artifactId}: {storage: string; artifactId?: string}) {
  const {t, language} = usePreferences();
  const location = useLocation();
  const navigate = useNavigate();
  const [initial] = useState(() => restore(storage, t("中心主题")));
  const [current, setCurrent] = useState(() => initial ?? draft(blank(t("中心主题"))));
  const {doc, revision} = current;
  const [past, setPast] = useState<Draft[]>([]);
  const [future, setFuture] = useState<Draft[]>([]);
  const [selected, select] = useState(doc.root.id);
  const node = find(doc.root, selected) ?? doc.root;
  const [zoom, setZoom] = useState(1);
  const [folded, setFolded] = useState(new Set<string>());
  const [prompt, setPrompt] = useState<string>(location.state?.mapPrompt ?? "");
  const [source, setSource] = useState("");
  const [incoming, setIncoming] = useState<MapDoc>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(!!initial);
  const svg = useRef<SVGSVGElement>(null);
  const titleInput = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [preview, setPreview] = useState<Topic>();
  const [menu, setMenu] = useState<{x: number; y: number}>();
  const [focusMode, setFocusMode] = useState(false);
  useEffect(() => {
    function close(e: PointerEvent) {
      if (!(e.target instanceof Element && e.target.closest(".mm-context"))) setMenu(undefined);
    }
    const controller = new AbortController();
    document.addEventListener(
      "keydown",
      (e) => {
        if (e.key === "Escape") {
          setMenu(undefined);
          setFocusMode(false);
        }
      },
      {signal: controller.signal},
    );
    document.addEventListener("pointerdown", close);
    return () => {
      document.removeEventListener("pointerdown", close);
      controller.abort();
    };
  }, []);
  const matches: Topic[] = [];
  function search(n: Topic) {
    if (n.text.toLowerCase().includes(query.trim().toLowerCase())) matches.push(n);
    for (const child of n.children) search(child);
  }
  if (query.trim()) search(doc.root);
  function locate() {
    if (!matches.length) return;
    setFolded(new Set());
    select(matches[(matches.indexOf(node) + 1) % matches.length].id);
  }
  function editTitle() {
    setFocusMode(false);
    requestAnimationFrame(() => {
      titleInput.current?.focus();
      titleInput.current?.select();
    });
  }
  function insert(id: string, sibling = false) {
    const child = topic(t("新分支"));
    if (
      change((d) => {
        const parent = sibling ? parentOf(d.root, id) : find(d.root, id);
        if (!parent) throw Error();
        const at = sibling ? parent.children.findIndex((c) => c.id === id) + 1 : parent.children.length;
        parent.children.splice(at, 0, child);
      }, child.id)
    )
      editTitle();
  }
  function remove(id: string) {
    if (id !== doc.root.id) change((d) => detach(d.root, id), parentOf(doc.root, id)?.id);
  }
  const expert = useWorkspace((s) => mindMapExpert(s.agents));
  const handle = useUi((s) => s.handle);
  const invalid = t("导图无效。请检查节点 ID、标题和层级，最多 500 个节点、12 层，每个标题限 100 字。");
  useEffect(() => {
    if (!initial && !past.length) return;
    try {
      localStorage.setItem(storage, JSON.stringify(current));
      setSaved(true);
    } catch {
      setSaved(false);
    }
  }, [storage, current, initial, past.length]);
  useEffect(() => {
    if (!artifactId) return;
    const controller = new AbortController();
    setIncoming(undefined);
    fetchArtifactBlob(artifactId)
      .then((blob) => blob.text())
      .then((raw) => {
        if (!controller.signal.aborted) setIncoming(parseMap(raw));
      })
      .catch(() => {
        if (!controller.signal.aborted) setError(t("无法读取导图产物。"));
      });
    return () => controller.abort();
  }, [artifactId, t]);

  function change(edit: (d: MapDoc) => void, id = node.id, documentKey = current.documentKey) {
    try {
      const next = structuredClone(doc);
      edit(next);
      const valid = parseMap(JSON.stringify(next));
      setPast([...past.slice(-49), current]);
      setFolded(new Set());
      setFuture([]);
      setCurrent(draft(valid, documentKey));
      select(id);
      setError("");
      return true;
    } catch {
      setError(invalid);
      return false;
    }
  }
  function replace(next: MapDoc, documentKey: string = crypto.randomUUID()) {
    if (
      change(
        (d) => {
          Object.assign(d, next, {base: undefined});
        },
        next.root.id,
        documentKey,
      )
    ) {
      setIncoming(undefined);
      setSource("");
      setZoom(1);
      if (artifactId) navigate("/office/mindmap", {replace: true});
      return true;
    }
    return false;
  }
  function move(id: string, target: string) {
    if (id === target || !find(doc.root, id) || find(find(doc.root, id) ?? doc.root, target)) return;
    change((d) => {
      const child = detach(d.root, id);
      if (child) find(d.root, target)?.children.push(child);
    }, id);
  }
  function read(raw: string) {
    try {
      setIncoming(parseMap(raw));
      setError("");
    } catch {
      setIncoming(undefined);
      setError(invalid);
    }
  }
  async function ask(branch: boolean) {
    setBusy(true);
    try {
      const agent = expert ?? (await installExpert(language));
      const request = branch
        ? t(
            "按要求修改这个分支，保留根 ID，返回含原 base 的 .mindmap.json，仅包含此分支。要求：{0}。数据：{1}",
            prompt.trim() || t("展开两层"),
            JSON.stringify({...doc, root: node, base: `${revision}:${node.id}`}, withoutEvidence),
          )
        : t("请生成可编辑的 .mindmap.json 思维导图。主题与要求：{0}", prompt.trim());
      useWorkspace.getState().addToDock(agent.id);
      useWorkspace.getState().setActive(agent.id);
      useChat.getState().setPendingPrompt(request);
      useChat.getState().setPendingTaskId(`make-mindmap:${agent.id}`);
      navigate("/chat");
    } catch (e) {
      handle(e);
    } finally {
      setBusy(false);
    }
  }
  const layoutLabels = [t("中心放射"), t("向右逻辑"), t("组织结构图"), t("大纲视图")];
  return (
    <section className={focusMode ? "mm-studio mm-focus" : "mm-studio"}>
      <div className="mm-bar">
        <strong>{t("智能导图")}</strong>
        <Button onClick={() => replace(blank(t("中心主题")))}>{t("新建导图")}</Button>
        <TemplateCenter
          apply={(map, instruction) => {
            replace(map);
            setPrompt(instruction);
            setFocusMode(false);
          }}
        />
        <FilePicker
          accept=".json,.xmind,.md,.txt,.docx,.pptx,.xlsx,.pdf"
          onFiles={(files) => {
            const file = files[0];
            if (file) {
              setIncoming(undefined);
              setError("");
              void importMap(file)
                .then(setIncoming)
                .catch(() =>
                  setError(
                    t(
                      "文件无法导入。请选择单画布 XMind、Markdown、Office、文本 PDF 或导图 JSON，文件不超过 20 MB，最多 500 个节点。",
                    ),
                  ),
                );
            }
          }}
        >
          {t("打开导图")}
        </FilePicker>
        <Button
          disabled={!past.length}
          onClick={() => {
            setFuture([current, ...future]);
            setCurrent(past[past.length - 1]);
            setPast(past.slice(0, -1));
            setFolded(new Set());
          }}
        >
          {t("撤销")}
        </Button>
        <Button
          disabled={!future.length}
          onClick={() => {
            setPast([...past, current]);
            setFolded(new Set());
            setCurrent(future[0]);
            setFuture(future.slice(1));
          }}
        >
          {t("重做")}
        </Button>
        <small>{saved ? t("草稿已保存到本机") : t("未能保存草稿，请导出源文件")}</small>
        <ResearchPanel
          selected={node}
          revision={revision}
          apply={(next, append) => {
            if (!append) return replace(next);
            return change((d) => {
              const target = find(d.root, node.id);
              if (!target) throw Error();
              if (target.text === next.root.text && !next.root.sources?.length)
                target.children.push(...next.root.children);
              else target.children.push(next.root);
            });
          }}
        />
        <Versions
          key={current.documentKey}
          documentKey={current.documentKey}
          doc={doc}
          storage={storage}
          restore={replace}
        />
        <Button onClick={() => setFocusMode(!focusMode)}>{focusMode ? t("退出专注") : t("专注模式")}</Button>
      </div>
      <div className="mm-body">
        <div className="mm-main">
          <div className="mm-bar">
            {layouts.map((l, i) => (
              <Button
                key={l}
                type={doc.layout === l ? "primary" : "text"}
                onClick={() =>
                  change((d) => {
                    d.layout = l;
                  })
                }
              >
                {layoutLabels[i]}
              </Button>
            ))}
            {(["teal", "blue", "plum"] as const).map((c, i) => (
              <Button
                key={c}
                aria-label={[t("青绿主题"), t("靛蓝主题"), t("紫红主题")][i]}
                aria-pressed={doc.theme === c}
                style={{color: colors[c][0]}}
                onClick={() =>
                  change((d) => {
                    d.theme = c;
                  })
                }
              >
                {doc.theme === c ? "◉" : "●"}
              </Button>
            ))}
            <Button aria-label={t("缩小")} onClick={() => setZoom(Math.max(0.2, zoom - 0.1))}>
              −
            </Button>
            <Button onClick={() => setZoom(1)}>{Math.round(zoom * 100)}%</Button>
            <Button aria-label={t("放大")} onClick={() => setZoom(Math.min(2, zoom + 0.1))}>
              +
            </Button>
          </div>
          <MapCanvas
            context={(id, x, y) => {
              select(id);
              setMenu({x, y});
            }}
            command={(id, key) => {
              select(id);
              if (key === "Tab") insert(id);
              if (key === "Enter") insert(id, id !== doc.root.id);
              if (key === "Delete") remove(id);
              if (key === "F2") editTitle();
            }}
            setZoom={setZoom}
            folded={folded}
            doc={doc}
            zoom={zoom}
            svg={svg}
            selected={node.id}
            select={select}
            move={move}
          />
          {preview && <MapPreview doc={{...doc, root: preview}} />}
        </div>
        <aside>
          <div className="mm-row">
            <Input
              placeholder={t("查找节点")}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") locate();
              }}
            />
            {query && (
              <Button disabled={!matches.length} onClick={locate}>
                {t("下一处 · {0} 个匹配", matches.length)}
              </Button>
            )}
          </div>
          {error && <p role="alert">{error}</p>}
          {incoming && (
            <div className="mm-import">
              <strong>{t("待导入：{0}", incoming.root.text)}</strong>
              {incoming.base ? (
                <Button
                  onClick={() => {
                    try {
                      replace(merge(doc, incoming, revision), current.documentKey);
                    } catch {
                      setError(t("原图已更改或分支不匹配，请重新生成。"));
                    }
                  }}
                >
                  {t("应用分支修改")}
                </Button>
              ) : (
                <Button onClick={() => replace(incoming)}>{t("替换当前导图")}</Button>
              )}
              <Button onClick={() => setIncoming(undefined)}>{t("取消")}</Button>
            </div>
          )}
          <strong>{t("选中节点")}</strong>
          <NodeEvidence key={revision + node.id} node={node} />
          {node.children.length > 0 && (
            <Button
              onClick={() => {
                const next = new Set(folded);
                if (!next.delete(node.id)) next.add(node.id);
                setFolded(next);
              }}
            >
              {folded.has(node.id) ? t("展开分支") : t("折叠分支")}
            </Button>
          )}
          <Input
            key={revision + node.id}
            ref={titleInput}
            aria-label={t("节点标题")}
            defaultValue={node.text}
            maxLength={100}
            onKeyDown={(e) => {
              if (e.key === "Enter") e.currentTarget.blur();
            }}
            onBlur={(e) => {
              const value = e.currentTarget.value.trim();
              if (!value) e.currentTarget.value = node.text;
              else if (value !== node.text)
                change((d) => {
                  const n = find(d.root, node.id);
                  if (n) {
                    n.text = value;
                    delete n.sources;
                    delete n.contributors;
                  }
                });
            }}
          />
          <div className="mm-row">
            <Button
              onClick={() => {
                const child = topic(t("新分支"));
                change((d) => find(d.root, node.id)?.children.push(child), child.id);
              }}
            >
              {t("添加子节点")}
            </Button>
            <Button disabled={node === doc.root} onClick={() => insert(node.id, true)}>
              {t("添加同级")}
            </Button>
            <Button
              danger
              disabled={node === doc.root}
              onClick={() => change((d) => detach(d.root, node.id), doc.root.id)}
            >
              {t("删除分支")}
            </Button>
          </div>
          <small>{t("拖到另一个节点上可移动整个分支。")}</small>
          <strong>{t("思维导图专家")}</strong>
          <Textarea
            rows={4}
            placeholder={t("输入新主题，或描述如何修改选中分支")}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
          />
          <LiveMap
            preview={setPreview}
            key={current.documentKey}
            doc={doc}
            node={node}
            revision={revision}
            prompt={prompt}
            apply={(next) => replace(next, next.root.id === doc.root.id ? current.documentKey : undefined)}
          />
          <div className="mm-row">
            <Button disabled={busy || !prompt.trim()} onClick={() => void ask(false)}>
              {t("生成新图")}
            </Button>
            <Button type="primary" disabled={busy || !saved} onClick={() => void ask(true)}>
              {t("AI 展开或修改")}
            </Button>
          </div>
          <small>{t("在对话中确认发送，完成后从附件打开导图。")}</small>
          <strong>{t("导出导图")}</strong>
          <OfficeTransfer root={doc.root} selected={node} />
          <div className="mm-row">
            {["mindmap.json", "xmind", "md", "svg", "png"].map((format) => (
              <Button
                key={format}
                size="small"
                onClick={() => {
                  if (svg.current)
                    void exportMap(doc, format, svg.current).catch(() => setError(t("导图导出失败")));
                }}
              >
                {format === "mindmap.json" ? t("源文件") : format.toUpperCase()}
              </Button>
            ))}
          </div>
          <Textarea
            rows={2}
            placeholder={t("也可粘贴导图 JSON")}
            value={source}
            onChange={(e) => setSource(e.target.value)}
          />
          <Button disabled={!source.trim()} onClick={() => read(source)}>
            {t("读取导图")}
          </Button>
        </aside>
      </div>
      {menu && (
        <div
          className="mm-context"
          style={{
            left: Math.max(0, Math.min(menu.x, window.innerWidth - 220)),
            top: Math.max(0, Math.min(menu.y, window.innerHeight - 290)),
          }}
        >
          <Button
            onClick={() => {
              setMenu(undefined);
              editTitle();
            }}
          >
            {t("编辑节点")} · F2
          </Button>
          <Button
            onClick={() => {
              setMenu(undefined);
              insert(node.id);
            }}
          >
            {t("添加子节点")} · Tab
          </Button>
          <Button
            disabled={node === doc.root}
            onClick={() => {
              setMenu(undefined);
              insert(node.id, true);
            }}
          >
            {t("添加同级")} · Enter
          </Button>
          <Button
            onClick={() => {
              setMenu(undefined);
              setFocusMode(false);
              setPrompt(t("展开两层"));
              requestAnimationFrame(() =>
                document.querySelector<HTMLElement>(".mm-studio aside textarea")?.focus(),
              );
            }}
          >
            {t("AI 展开或修改")}
          </Button>
          <Button
            danger
            disabled={node === doc.root}
            onClick={() => {
              setMenu(undefined);
              remove(node.id);
            }}
          >
            {t("删除分支")} · Del
          </Button>
          <Button onClick={() => setMenu(undefined)}>{t("关闭")}</Button>
        </div>
      )}
    </section>
  );
}

function parentOf(n: Topic, id: string): Topic | undefined {
  if (n.children.some((c) => c.id === id)) return n;
  for (const child of n.children) {
    const hit = parentOf(child, id);
    if (hit) return hit;
  }
}
