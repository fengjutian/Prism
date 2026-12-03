import {useEffect,useState} from "react";
import {Plus, Plug} from "lucide-react";
import {api} from "../../api";
import {Button, Dialog, Input, Table} from "../../shared/ui/controls";
import type {LocalModelProvider} from "../../types";
import {usePreferences} from "../../preferences/Preferences";
import "./model-providers.css";

const presets=[
  {id:"deepseek",name:"DeepSeek",base_url:"https://api.deepseek.com",models:["deepseek-v4-pro","deepseek-flash"]},
  {id:"minimax",name:"MiniMax",base_url:"https://api.minimax.io/v1",models:["MiniMax-M3.1-Flash"]},
  {id:"kimi",name:"Kimi",base_url:"https://api.moonshot.cn/v1",models:["kimi-k2.5"]},
  {id:"qwen",name:"Qwen",base_url:"https://dashscope.aliyuncs.com/compatible-mode/v1",models:["qwen-plus"]},
];
const blank:LocalModelProvider={id:"",name:"",base_url:"",enabled:false,models:[],has_key:false};

type DefaultModelSource="catalog"|"env"|"unset";

export function ModelProviders({onError}:{onError:(error:unknown)=>void}) {
  const {t}=usePreferences();
  const [providers,setProviders]=useState<LocalModelProvider[]>([]);
  const [loading,setLoading]=useState(true);
  const [loadError,setLoadError]=useState<string|null>(null);
  const [loadAttempt,setLoadAttempt]=useState(0);
  const [draft,setDraft]=useState<LocalModelProvider|null>(null);
  const [draftError,setDraftError]=useState<string|null>(null);
  const [key,setKey]=useState("");
  const [modelText,setModelText]=useState("");
  const [busy,setBusy]=useState(false);
  const [tested,setTested]=useState<string[]|null>(null);
  const [editing,setEditing]=useState(false);
  const [defaultModel,setDefaultModel]=useState("");
  const [defaultSource,setDefaultSource]=useState<DefaultModelSource>("unset");
  const [savingDefault,setSavingDefault]=useState(false);
  const [modelOptions,setModelOptions]=useState<string[]>([]);

  useEffect(()=>{
    const controller=new AbortController();
    const signal=AbortSignal.any([controller.signal,AbortSignal.timeout(10_000)]);
    setLoading(true);
    setLoadError(null);
    api.localModelProviders(signal).then((items)=>{
      if(!controller.signal.aborted) setProviders(items);
    }).catch((error)=>{
      if(!controller.signal.aborted) setLoadError(error instanceof Error?error.message:String(error));
    }).finally(()=>{
      if(!controller.signal.aborted) setLoading(false);
    });
    return ()=>controller.abort();
  },[loadAttempt]);

  /** 默认模型与可选模型清单都是可选能力：拿不到只影响填写便利性，不阻塞供应商管理。 */
  useEffect(()=>{
    let stale=false;
    api.defaultModel().then((result)=>{
      if(stale) return;
      setDefaultModel(result.model);
      setDefaultSource(result.source);
    }).catch(()=>{ /* 读不到就保持空，保存时会给出真实错误 */ });
    api.enabledModels().then((result)=>{ if(!stale) setModelOptions(result.models); })
      .catch(()=>{ /* 模型目录不可用时仍可手填模型名 */ });
    return ()=>{stale=true;};
  },[]);

  async function saveDefault() {
    if(savingDefault) return;
    setSavingDefault(true);
    try {
      const result=await api.saveDefaultModel(defaultModel.trim());
      setDefaultModel(result.model);
      setDefaultSource(result.source);
    } catch(error) { onError(error); }
    finally { setSavingDefault(false); }
  }

  function defaultModelHint():string {
    if(defaultSource==="catalog") return t("生效中：来自模型目录设置。");
    if(defaultSource==="env") return t("当前取自环境变量 MODEL_NAME；保存后以这里为准。");
    return t("未设置默认模型，新建 Agent 时需要手动填写。");
  }

  function open(provider:LocalModelProvider,existing=false) {
    setDraftError(null);
    setDraft(provider);
    setEditing(existing);
    setKey("");
    setModelText(provider.models.join("\n"));
    setTested(null);
  }

  async function save(test=false) {
    if(!draft||busy) return;
    setDraftError(null);
    if(!editing&&providers.some((provider)=>provider.id===draft.id)) {
      setDraftError(t("供应商 ID 已存在，请从列表编辑。"));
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
      void api.enabledModels().then((result)=>setModelOptions(result.models)).catch(()=>setModelOptions([]));
      setKey("");
      if(test) {
        setDraft(saved);
        setEditing(true);
        setTested((await api.testModelProvider(saved.id)).models);
      } else setDraft(null);
    } catch(error) { setDraftError(error instanceof Error?error.message:String(error)); }
    finally { setBusy(false); }
  }

  const closeDraft=()=>{
    if(busy) return;
    setDraft(null);
    setKey("");
  };

  return <>
    <section className="knowledge-list-panel model-provider-setup" aria-label={t("供应商预设")}>
      <div className="model-provider-heading">
        <h3>{t("模型供应商")}</h3>
        <Button disabled={loading||!!loadError} onClick={()=>open(blank)}>
          <Plus size={16} aria-hidden="true"/>{t("自定义供应商")}
        </Button>
      </div>
      <div className="model-provider-grid">
        {presets.map((preset)=>{
          const existing=providers.find((item)=>item.id===preset.id);
          return <Button key={preset.id} className="model-provider-card" disabled={loading||!!loadError}
            aria-label={`${preset.name} · ${t(existing?"编辑":"配置")}`}
            onClick={()=>open(existing??{...blank,...preset},Boolean(existing))}>
            <Plug size={18} aria-hidden="true"/>
            <span><strong>{preset.name}</strong><small>{t(existing?"编辑":"配置")}</small></span>
          </Button>;
        })}
      </div>
    </section>
    <section className="knowledge-list-panel default-model-panel">
      <div className="knowledge-list-toolbar">
        <Input list="default-model-options" value={defaultModel} maxLength={120}
          aria-label={t("默认模型")} placeholder={t("例如 local:deepseek:deepseek-v4-pro")}
          onChange={(event)=>setDefaultModel(event.target.value)}/>
        <datalist id="default-model-options">
          {modelOptions.map((model)=><option key={model} value={model}/>)}
        </datalist>
        <Button variant="primary" disabled={savingDefault} onClick={()=>void saveDefault()}>
          {savingDefault?t("保存中…"):t("保存默认模型")}
        </Button>
      </div>
      <p className="muted">{t("新建 Agent 时未指定模型就用它；清空后保存等于取消设置。")}</p>
      <p className="muted" role="status">{defaultModelHint()}</p>
    </section>
    <section className="knowledge-list-panel" aria-busy={loading}>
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
          {loadError&&<tr><td colSpan={6}>
            <span role="alert">{t("模型供应商")} · {t("数据未加载")} · {loadError}</span>{" "}
            <Button onClick={()=>setLoadAttempt(attempt=>attempt+1)}>{t("重试")}</Button>
          </td></tr>}
          {!providers.length&&!loadError&&<tr><td colSpan={6}>{t(loading?"加载中…":"还没有模型供应商。")}</td></tr>}
        </tbody>
      </Table>
    </section>
    {draft&&<Dialog open wide title={draft.name||t("自定义供应商")} closeLabel={t("关闭")} closeDisabled={busy}
      onOpenChange={(open)=>{if(!open) closeDraft();}}>
      <form className="ui-dialog-form" onSubmit={(event)=>{event.preventDefault();void save();}}>
        {draftError&&<div className="model-provider-form-error" role="alert">{draftError}</div>}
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
          <Button type="button" disabled={busy} onClick={closeDraft}>{t("取消")}</Button>
          <Button disabled={busy} onClick={(event)=>{
            if(event.currentTarget.form?.reportValidity()) void save(true);
          }}>{t("保存并测试连接")}</Button>
          <Button type="submit" variant="primary" disabled={busy}>{t("保存")}</Button>
        </div>
      </form>
    </Dialog>}
  </>;
}
