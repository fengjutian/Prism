import {useEffect,useState} from "react";
import {Plus, Plug} from "lucide-react";
import {api} from "../../api";
import {Button, Dialog, Input, Table} from "../../shared/ui/controls";
import type {LocalModelProvider} from "../../types";
import {usePreferences} from "../../preferences/Preferences";

const presets=[
  {id:"minimax",name:"MiniMax",base_url:"https://api.minimax.io/v1",models:["MiniMax-M3.1-Flash"]},
  {id:"deepseek",name:"DeepSeek",base_url:"https://api.deepseek.com",models:["deepseek-v4-pro","deepseek-flash"]},
];
const blank:LocalModelProvider={id:"",name:"",base_url:"",enabled:false,models:[],has_key:false};

export function ModelProviders({onError}:{onError:(error:unknown)=>void}) {
  const {t}=usePreferences();
  const [providers,setProviders]=useState<LocalModelProvider[]>([]);
  const [loading,setLoading]=useState(true);
  const [draft,setDraft]=useState<LocalModelProvider|null>(null);
  const [key,setKey]=useState("");
  const [modelText,setModelText]=useState("");
  const [busy,setBusy]=useState(false);
  const [tested,setTested]=useState<string[]|null>(null);
  const [editing,setEditing]=useState(false);

  useEffect(()=>{
    let stale=false;
    api.localModelProviders().then((items)=>{if(!stale) setProviders(items);})
      .catch((error)=>{if(!stale) onError(error);})
      .finally(()=>{if(!stale) setLoading(false);});
    return ()=>{stale=true;};
  },[onError]);

  function open(provider:LocalModelProvider,existing=false) {
    setDraft(provider);
    setEditing(existing);
    setKey("");
    setModelText(provider.models.join("\n"));
    setTested(null);
  }

  async function save(test=false) {
    if(!draft||busy) return;
    if(!editing&&providers.some((provider)=>provider.id===draft.id)) {
      onError(new Error(t("供应商 ID 已存在，请从列表编辑。")));
      return;
    }
    setBusy(true);
    setTested(null);
    try {
      const saved=await api.saveModelProvider(draft.id,{
        name:draft.name,base_url:draft.base_url,api_key:key.trim()||undefined,
        enabled:draft.enabled,models:modelText.split(/\r?\n/).map((model)=>model.trim()).filter(Boolean),
      });
      setProviders((items)=>[...items.filter((item)=>item.id!==saved.id),saved]);
      setKey("");
      if(test) {
        setDraft(saved);
        setEditing(true);
        setTested((await api.testModelProvider(saved.id)).models);
      } else setDraft(null);
    } catch(error) { onError(error); }
    finally { setBusy(false); }
  }

  return <>
    <section className="knowledge-list-panel" aria-busy={loading}>
      <div className="knowledge-list-toolbar">
        <Button variant="primary" disabled={loading} onClick={()=>open(blank)}>
          <Plus size={16} aria-hidden="true"/>{t("新增供应商")}
        </Button>
      </div>
      <Table aria-label={t("模型供应商")}>
        <thead><tr>{["名称","API 地址","密钥","状态","模型","操作"].map((label)=><th key={label} scope="col">{t(label)}</th>)}</tr></thead>
        <tbody>
          {providers.map((item)=><tr key={item.id}>
            <td>{item.name}</td><td>{item.base_url}</td>
            <td>{t(item.has_key?"已配置":"未配置")}</td>
            <td>{t(item.enabled?"启用":"停用")}</td>
            <td>{item.models.length}</td>
            <td><Button variant="link" onClick={()=>open(item,true)}>{t("编辑")}</Button></td>
          </tr>)}
          {!providers.length&&<tr><td colSpan={6}>{t(loading?"加载中…":"还没有模型供应商。")}</td></tr>}
        </tbody>
      </Table>
    </section>
    {draft&&<Dialog open title={t("模型供应商")} onOpenChange={(open)=>{if(!open&&!busy){setDraft(null);setKey("");}}}>
      <form className="ui-dialog-form" onSubmit={(event)=>{event.preventDefault();void save();}}>
        {!editing&&<fieldset className="model-provider-templates">
          <legend>{t("供应商预设")}</legend>
          <div className="memory-actions">
            {presets.map((preset)=><Button key={preset.id}
              disabled={busy||providers.some((item)=>item.id===preset.id)}
              onClick={()=>open({...blank,...preset})}>
              <Plug size={16} aria-hidden="true"/>{preset.name}
            </Button>)}
          </div>
        </fieldset>}
        <label>{t("供应商 ID")}
          <Input required pattern="[a-z][a-z0-9-]{0,39}" readOnly={editing} value={draft.id}
            onChange={(event)=>setDraft({...draft,id:event.target.value})}/>
        </label>
        <label>{t("名称")}
          <Input required maxLength={80} value={draft.name} onChange={(event)=>setDraft({...draft,name:event.target.value})}/>
        </label>
        <label>{t("API 地址")}
          <Input required type="url" maxLength={512} value={draft.base_url}
            onChange={(event)=>setDraft({...draft,base_url:event.target.value})}/>
        </label>
        <label>API Key
          <Input type="password" autoComplete="new-password" value={key}
            placeholder={t(draft.has_key?"已配置，留空保留":"未配置")} onChange={(event)=>setKey(event.target.value)}/>
        </label>
        <label>{t("启用的模型 ID（每行一个）")}
          <textarea className="ctl-input" rows={4} value={modelText} onChange={(event)=>setModelText(event.target.value)}/>
          <small className="muted">{t("可先填写密钥并测试连接，再从返回的目录填入模型 ID。")}</small>
        </label>
        <div>
          <label style={{display:"inline-flex",alignItems:"center"}}>
            <input type="checkbox" checked={draft.enabled} onChange={(event)=>setDraft({...draft,enabled:event.target.checked})}/>
            {t("启用供应商")}
          </label>
        </div>
        {tested&&<section aria-live="polite">
          <p>{t("目录连接成功 ·")} {tested.length} {t("个模型")}</p>
          {!!tested.length&&<Button onClick={()=>setModelText(tested.filter((model)=>(
            `local:${draft.id}:${model}`.length<=120&&!/[\s*]/.test(model)
          )).slice(0,200).join("\n"))}>{t("填入发现的模型")}</Button>}
        </section>}
        <div className="memory-actions">
          <Button disabled={busy} onClick={(event)=>{
            if(event.currentTarget.form?.reportValidity()) void save(true);
          }}>{t("保存并测试连接")}</Button>
          <Button type="submit" variant="primary" disabled={busy}>{t("保存")}</Button>
        </div>
      </form>
    </Dialog>}
  </>;
}
