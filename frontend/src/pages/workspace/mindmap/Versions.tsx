import {Button} from "@prism/ui";
import {useState} from "react";
import {api, request, ApiError} from "../../../api";
import {usePreferences} from "../../../preferences/Preferences";
import {installExpert, mindMapExpert} from "./expert";
import {useWorkspace} from "../../../stores/workspace";
import {type MapDoc, parseMap} from "./model";

type Snapshot = {revision: number; files: {name: string; text: string}[]};
type Link = {id: string; revision: number};
const prefix = "MindMap · ";
const path = (id: string) => `/conversations/${encodeURIComponent(id)}/canvas`;
export async function saveVersion(link: Link, doc: MapDoc) {
  const payload: Snapshot = {
    revision: link.revision,
    files: [{name: "map.mindmap.json", text: JSON.stringify(doc)}],
  };
  const saved = await request<Snapshot>(path(link.id), {method: "PUT", body: JSON.stringify(payload)});
  return {...link, revision: saved.revision};
}

export function Versions({
  documentKey,
  doc,
  storage,
  restore,
}: {
  doc: MapDoc;
  storage: string;
  documentKey: string;
  restore: (map: MapDoc, documentKey: string) => void;
}) {
  const {t, language} = usePreferences();
  const expert = useWorkspace((s) => mindMapExpert(s.agents));
  const key = `${storage}.cloud.${documentKey}`;
  const [link, setLink] = useState<Link | undefined>(() => {
    try {
      return JSON.parse(localStorage.getItem(key) ?? "null") ?? undefined;
    } catch {
      return undefined;
    }
  });
  const [books, setBooks] = useState<{id: string; title: string}[]>([]);
  const [history, setHistory] = useState<number[]>([]);
  const [preview, setPreview] = useState<{map: MapDoc; source: Link; version: number}>();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  function remember(source: Link, target: string) {
    localStorage.setItem(`${storage}.cloud.${target}`, JSON.stringify(source));
    if (documentKey === target) setLink(source);
  }
  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setMessage("");
    setPreview(undefined);
    try {
      await fn();
    } catch (e) {
      setMessage(
        e instanceof ApiError && e.status === 409
          ? t("云端已有新版本，请重新打开或另存副本。")
          : t("无法访问导图版本，请检查网络和权限。"),
      );
    } finally {
      setBusy(false);
    }
  }
  async function save(copy: boolean) {
    let target = copy ? undefined : link;
    if (!target) {
      const agent = expert ?? (await installExpert(language));
      const chat = await api.createConversation(agent.id, "ask");
      await api.updateConversation(chat.id, {title: prefix + doc.root.text});
      target = {id: chat.id, revision: 0};
    }
    const next = await saveVersion(target, doc);
    remember(next, documentKey);
    setMessage(t("已保存版本 {0}", next.revision));
    setHistory([]);
    setBooks([]);
    setOpen(false);
  }
  async function list() {
    const versions = link ? await request<number[]>(`${path(link.id)}/history`) : [];
    setHistory(versions);
    if (expert) {
      const maps: {id: string; title: string}[] = [];
      for (let offset = 0; ; ) {
        const page = await request<{total: number; items: {id: string; title: string}[]}>(
          `/agents/${encodeURIComponent(expert.id)}/conversations?limit=100&offset=${offset}`,
        );
        maps.push(...page.items.filter((c) => c.title.startsWith(prefix)));
        offset += page.items.length;
        if (!page.items.length || offset >= page.total) break;
      }
      setBooks(maps);
    }
    setOpen(true);
  }
  async function load(id: string, version?: number) {
    const current = await request<Snapshot>(path(id));
    const snap = version ? await request<Snapshot>(`${path(id)}/history/${version}`) : current;
    if (
      snap.files.length !== 1 ||
      snap.files[0].name !== "map.mindmap.json" ||
      current.files.length !== 1 ||
      current.files[0].name !== "map.mindmap.json"
    )
      throw Error();
    const map = parseMap(snap.files[0].text);
    setPreview({map, source: {id, revision: current.revision}, version: snap.revision});
  }
  return (
    <>
      <Button disabled={busy} onClick={() => void run(() => save(false))}>
        {link ? t("保存版本 · {0}", link.revision) : t("保存到云端")}
      </Button>
      <Button disabled={busy} onClick={() => (open ? setOpen(false) : void run(list))}>
        {t("云端与历史")}
      </Button>
      {message && <small role="status">{message}</small>}
      {open && (
        <div className="mm-history">
          <Button disabled={busy} onClick={() => void run(() => save(true))}>
            {t("另存云端副本")}
          </Button>
          {link && (
            <Button disabled={busy} onClick={() => void run(() => load(link.id))}>
              {t("重新载入最新版本")}
            </Button>
          )}
          {link &&
            history.map((v) => (
              <Button disabled={busy} key={v} onClick={() => void run(() => load(link.id, v))}>
                v{v}
              </Button>
            ))}
          {books.map((b) => (
            <Button disabled={busy} key={b.id} onClick={() => void run(() => load(b.id))}>
              {b.title}
            </Button>
          ))}
          {!books.length && !link && <small>{t("还没有云端导图")}</small>}
          {preview && (
            <Button
              type="primary"
              onClick={() => {
                const target = crypto.randomUUID();
                remember(preview.source, target);
                restore(preview.map, target);
                setOpen(false);
                setPreview(undefined);
              }}
            >
              {t("恢复「{0}」版本 {1} 到本机", preview.map.root.text, preview.version)}
            </Button>
          )}
        </div>
      )}
    </>
  );
}
