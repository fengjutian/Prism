import {useEffect, useState, useRef} from "react";
import {getApiBase} from "../../../client/config";
import {useAuth} from "../../../stores/auth";
import type {PPTSlide} from "./PPTDocument";

export type Original = {file?: File; artifactId?: string; name: string; slides: PPTSlide[]};
export type Draft = {
  id: string;
  name: string;
  slides: PPTSlide[];
  theme: number;
  index: number;
  original?: Original;
  updated: number;
};

function database() {
  return new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open("prism-ppt-drafts", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("drafts");
    request.onerror = () => reject(request.error);
    request.onsuccess = () => resolve(request.result);
  });
}
async function records(owner: string, action?: (store: IDBObjectStore) => void) {
  const db = await database();
  try {
    return await new Promise<Draft[]>((resolve, reject) => {
      const tx = db.transaction("drafts", action ? "readwrite" : "readonly");
      const store = tx.objectStore("drafts");
      action?.(store);
      const query = action ? undefined : store.getAll(IDBKeyRange.bound([owner, ""], [owner, "\uffff"]));
      tx.oncomplete = () => resolve(query?.result ?? []);
      tx.onabort = () => reject(tx.error);
    });
  } finally {
    db.close();
  }
}
export function usePPTDrafts(draft: Omit<Draft, "updated">, editing: boolean) {
  const me = useAuth((s) => s.me);
  const owner = me && !me.impersonator ? JSON.stringify([getApiBase(), me.key_id]) : "";
  const [items, setItems] = useState<Draft[]>([]);
  const [status, setStatus] = useState<"saving" | "saved" | "error">("saving");
  const pending = useRef<(() => void) | undefined>(undefined);
  useEffect(
    () => () => {
      if (owner && editing) pending.current?.();
      pending.current = undefined;
    },
    [editing, owner],
  );
  const {id, name, slides, theme, index, original} = draft;
  useEffect(() => {
    let active = true;
    if (!owner || editing) return;
    records(owner)
      .then((rows) => {
        if (active) setItems(rows.sort((a, b) => b.updated - a.updated));
      })
      .catch(() => {
        if (active) setStatus("error");
      });
    return () => {
      active = false;
    };
  }, [owner, editing]);
  useEffect(() => {
    if (!owner || !editing || !slides.length) return;
    let active = true;
    setStatus("saving");
    const save = () => {
      pending.current = undefined;
      const value: Draft = {id, name, slides, theme, index, original, updated: Date.now()};
      records(owner, (store) => store.put(value, [owner, id]))
        .then(() => {
          if (active) setStatus("saved");
        })
        .catch(() => {
          if (active) setStatus("error");
        });
    };
    const timer = window.setTimeout(save, 350);
    const flush = () => {
      window.clearTimeout(timer);
      save();
    };
    pending.current = flush;
    window.addEventListener("pagehide", flush);
    return () => {
      active = false;
      window.removeEventListener("pagehide", flush);
      window.clearTimeout(timer);
    };
  }, [owner, editing, id, name, slides, theme, index, original]);
  async function remove(key: string) {
    try {
      await records(owner, (store) => store.delete([owner, key]));
      setItems((rows) => rows.filter((row) => row.id !== key));
    } catch {
      setStatus("error");
    }
  }
  return {items, remove, status: owner ? status : "error"};
}
