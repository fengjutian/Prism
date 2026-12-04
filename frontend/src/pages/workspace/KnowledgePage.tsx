import {useEffect,useState} from "react";
import {useSearchParams} from "react-router-dom";
import {KnowledgePanel} from "../../features/knowledge/KnowledgePanel";
import type {DocumentFocus} from "../../features/knowledge/KnowledgePanel";
import {api} from "../../api";
import {useAuth} from "../../stores/auth";
import {useUi} from "../../stores/ui";

export function KnowledgePage() {
  const [params]=useSearchParams();
  const baseId=params.get("base");
  const docId=params.get("doc");
  const excerpt=params.get("q") ?? "";
  const handleError=useUi((state)=>state.handle);
  const me=useAuth((state)=>state.me);
  const [focus,setFocus]=useState<DocumentFocus|null>(null);

  useEffect(()=>{
    if(!baseId || !docId) { setFocus(null); return; }
    let stale=false;
    Promise.all([api.knowledgeBase(baseId),api.knowledgeDocument(baseId,docId)])
      .then(([base,document])=>{ if(!stale) setFocus({base,document,excerpt}); })
      .catch((error)=>{ if(!stale) handleError(error); });
    return ()=>{ stale=true; };
  },[baseId,docId,excerpt,handleError]);

  return <KnowledgePanel me={me} onError={handleError} initialFocus={focus}/>;
}
