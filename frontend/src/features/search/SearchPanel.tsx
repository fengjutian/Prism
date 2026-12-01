import {useState} from "react";
import type {FormEvent} from "react";
import {api,type SearchHit} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import "./search.css";

const groups = [
  {kind:"agent", label:"Agent"},
  {kind:"conversation", label:"会话"},
  {kind:"message", label:"消息"},
  {kind:"memory", label:"长期记忆"},
  {kind:"document", label:"知识库文档"},
  {kind:"artifact", label:"产物"},
] as const;

export function SearchPanel({onOpen,onError}:{
  onOpen:(hit:SearchHit)=>Promise<void>;onError:(error:unknown)=>void;
}) {
  const {t}=usePreferences();
  const [query,setQuery]=useState("");
  const [result,setResult]=useState<{query:string;hits:SearchHit[]}|null>(null);
  const [busy,setBusy]=useState(false);
  const [opening,setOpening]=useState(false);

  async function search(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const keyword=query.trim();
    if(keyword.length<2 || busy || opening) return;
    setResult(null);
    setBusy(true);
    try { setResult({query:keyword,hits:await api.searchWorkspace(keyword)}); }
    catch(error) { onError(error); }
    finally { setBusy(false); }
  }

  async function open(hit:SearchHit) {
    if(opening || busy) return;
    setOpening(true);
    try { await onOpen(hit); }
    catch(error) { onError(error); }
    finally { setOpening(false); }
  }

  return <section className="search-page" aria-label={t("工作区搜索")}>
    <form className="chat search-form" onSubmit={search}>
      <label htmlFor="workspace-search">{t("搜索 Agent、会话、消息、记忆、文档和产物")}</label>
      <div>
        <input id="workspace-search" className="field" type="search" value={query} maxLength={100}
          placeholder={t("输入至少 2 个字符")} onChange={event=>setQuery(event.target.value)}/>
        <button className="primary" type="submit" disabled={query.trim().length<2 || busy || opening}>
          {t(busy?"搜索中…":"搜索")}
        </button>
      </div>
    </form>
    {result && <div aria-busy={opening}>
      <p className="muted" role="status">{result.hits.length
        ? t("「{0}」的搜索结果",result.query) : t("未找到匹配结果。")}</p>
      {groups.map(group=>{
        const hits=result.hits.filter(hit=>hit.kind===group.kind);
        return hits.length>0 && <section className="chat search-group" key={group.kind}>
          <h2>{t(group.label)}</h2>
          <ul>{hits.map(hit=><li key={hit.id}>
            <button type="button" disabled={opening || busy} onClick={()=>void open(hit)}>
              {hit.title && <strong>{hit.title}</strong>}
              {hit.excerpt && <span>{hit.excerpt}</span>}
            </button>
          </li>)}</ul>
        </section>;
      })}
    </div>}
  </section>;
}
