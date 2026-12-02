import {useCallback,useEffect,useState} from "react";
import {Button, Card, Empty, Input, Select, Space, Table, Tag, Typography} from "antd";
import {ArrowLeftRight, Plus, Save} from "lucide-react";
import {Button as UiButton, Dialog} from "../../shared/ui/controls";
import type {TableColumnsType} from "antd";
import {api} from "../../api";
import type {Agent,Me,Memory as MemoryRow} from "../../types";
import {time} from "../../shared/format";
import {MemoryTransfer} from "./MemoryTransfer";
import {usePreferences} from "../../preferences/Preferences";

export function MemoryPanel({agents,me,onError,initialFocus}:{
  agents:Agent[];me:Me|null;onError:(err:unknown)=>void;initialFocus:MemoryRow|null;
}) {
  const [dialog,setDialog]=useState<"create"|"transfer"|null>(null);
  const {t,language}=usePreferences();
  const [items,setItems]=useState<MemoryRow[]>([]);
  const [content,setContent]=useState("");
  const [scope,setScope]=useState("");
  const [query,setQuery]=useState("");
  const [busy,setBusy]=useState(false);
  const [loading,setLoading]=useState(true);
  const [focused,setFocused]=useState(initialFocus);
  const shown=focused ? [focused,...items.filter(item=>item.id!==focused.id)] : items;

  const reload=useCallback(async (q?:string)=>{
    try { setItems((await api.memories(q)).items); }
    catch(err) { onError(err); }
    finally { setLoading(false); }
  },[onError]);

  useEffect(()=>{ void reload(); },[reload]);

  async function add(){
    if(!content.trim()||busy) return;
    setBusy(true);
    try{
      await api.createMemory({content:content.trim(),agent_id:scope||undefined});
      setContent("");
      setDialog(null);
      await reload(query||undefined);
    }catch(err){onError(err);}
    finally{setBusy(false);}
  }

  async function remove(item:MemoryRow){
    setBusy(true);
    try{
      await api.deleteMemory(item.id);
      if(focused?.id===item.id) setFocused(null);
      await reload(query||undefined);
    }catch(err){onError(err);}
    finally{setBusy(false);}
  }

  const columns:TableColumnsType<MemoryRow>=[
    {title:t("内容"),dataIndex:"content",key:"content",
      render:(value:string,item)=><span>
        {focused?.id===item.id&&<Tag color="processing" style={{marginInlineEnd:6}}>{t("搜索命中")}</Tag>}
        {value}
      </span>},
    {title:t("范围"),dataIndex:"agent_id",key:"scope",width:110,
      render:(agentId:string|null)=>agentId
        ? <Tag>Agent</Tag>
        : <Tag color="geekblue">{t("租户")}</Tag>},
    {title:t("时间"),dataIndex:"created_at",key:"created_at",width:170,
      render:(value:string)=><Typography.Text type="secondary">{time(value,language)}</Typography.Text>},
    {title:"",key:"actions",width:90,align:"right",
      render:(_,item)=><Button danger type="text" disabled={busy}
        onClick={()=>void remove(item)}>{t("删除")}</Button>},
  ];

  return <div className="workspace-page">
    <Card size="small" title={`${t("共")} ${shown.length} ${t("条")}`} extra={<Space wrap>
      {me?.permissions.includes("write:agents")&&<UiButton onClick={()=>setDialog("transfer")}>
        <ArrowLeftRight className="workspace-tab-icon" aria-hidden="true"/>{t("Agent 记忆迁移")}
      </UiButton>}
      <UiButton variant="primary" onClick={()=>setDialog("create")}>
        <Plus className="workspace-tab-icon" aria-hidden="true"/>{t("记一条")}
      </UiButton>
    </Space>}>
          <Input.Search value={query} allowClear aria-label={t("按关键词过滤")}
            style={{width:"min(100%, 360px)",marginBottom:16}}
            placeholder={t("按关键词过滤")}
            onChange={(event)=>setQuery(event.target.value)}
            onSearch={(value)=>{ setFocused(null); void reload(value.trim()||undefined); }}/>
          <Table<MemoryRow> rowKey="id" size="small" columns={columns} dataSource={shown}
            loading={loading} pagination={false} scroll={{x:520}}
            rowClassName={(item)=>focused?.id===item.id?"search-match":""}
            locale={{emptyText:<Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有记忆。")}/>}}/>
    </Card>
    <Dialog open={dialog==="create"} title={t("记一条")} onOpenChange={(open)=>{
      if(!open&&!busy) setDialog(null);
    }}>
        <div className="stack">
          <Input.TextArea rows={4} value={content} className="memory-content"
            placeholder={t("值得跨会话记住的事实，例如：项目统一使用深色主题")}
            onChange={(event)=>setContent(event.target.value)}/>
          <Select value={scope} onChange={setScope} style={{width:"100%"}} aria-label={t("范围")}
            options={[{value:"",label:t("租户级（所有 Agent 可见）")},
              ...agents.map((item)=>({value:item.id,label:item.name}))]}/>
          <Button type="primary" icon={<Save className="workspace-tab-icon" aria-hidden="true"/>}
            style={{alignSelf:"start"}} loading={busy} disabled={!content.trim()} onClick={()=>void add()}>
            {t("保存记忆")}
          </Button>
        </div>
        <Typography.Paragraph type="secondary" style={{marginTop:12,marginBottom:0}}>
          {t("运行时按词法相关度自动注入相关条目（最多 5 条）。这是关键词召回，不是语义检索。")}
        </Typography.Paragraph>
    </Dialog>
    {me?.permissions.includes("write:agents")&&<Dialog open={dialog==="transfer"}
      title={t("Agent 记忆迁移")} onOpenChange={(open)=>{ if(!open) setDialog(null); }}>
          <MemoryTransfer agents={agents} onError={onError} onImported={()=>void reload(query||undefined)}/>
    </Dialog>}
  </div>;
}
