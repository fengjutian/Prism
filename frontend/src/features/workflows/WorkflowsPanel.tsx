import {useCallback,useEffect,useMemo,useState} from "react";
import {
  Alert, Button, Card, Descriptions, Empty, Form, Input, Modal, Popconfirm, Select, Space, Table, Tabs, Tag, Tooltip,
} from "../../shared/ui/kit";
import {Workflow, FilePlus, CirclePlay} from "lucide-react";
import type {TableColumnsType} from "../../shared/ui/kit";
import {Trash2 as DeleteOutlined, CirclePlay as PlayCircleOutlined, RefreshCw as ReloadOutlined, Check, Save} from "lucide-react";
import {api} from "../../api";
import type {Agent,WorkflowDefinition,WorkflowExecutionDetail} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";
import {lazy,Suspense} from "react";

const WorkflowJsonEditor=lazy(()=>import("./WorkflowJsonEditor"));

/**
 * 工作流（编排）视图。
 *
 * 本期刻意不做拖拽画布：定义用 DSL 文本编辑，图用 mermaid 只读渲染。
 * 编辑器成本集中在每节点配置表单与连线合法性，而这里的用户是开发者。
 * 设计取舍见 docs/features/workflow-dsl.md §4。
 */
function sampleSpec(agentName:string):string{
  return JSON.stringify({
    name:"审批后发布",
    nodes:[
      {id:"draft",kind:"agent",agent:agentName,prompt:"为 {{input.topic}} 写一段不超过 100 字的摘要"},
      {id:"confirm",kind:"approval",ask:"确认发布：{{draft.text}}"},
      {id:"publish",kind:"noop",input:{published:true}},
    ],
    edges:[{from:"draft",to:"confirm"},{from:"confirm",to:"publish"}],
    output:{body:"{{draft.text}}"},
  },null,2);
}

function statusColor(status:string):string{
  if(status==="succeeded") return "success";
  if(status==="failed") return "error";
  if(status==="waiting_approval") return "warning";
  if(status==="running") return "processing";
  return "default";
}

export function WorkflowsPanel({agents,onError}:{agents:Agent[];onError:(err:unknown)=>void}) {
  const {t,language}=usePreferences();
  const [definitions,setDefinitions]=useState<WorkflowDefinition[]>([]);
  const [selected,setSelected]=useState<string>("");
  const [activeTab,setActiveTab]=useState("definitions");
  const [executions,setExecutions]=useState<WorkflowExecutionDetail[]>([]);
  const [detail,setDetail]=useState<WorkflowExecutionDetail|null>(null);
  const [mermaid,setMermaid]=useState("");
  const [runInput,setRunInput]=useState("{}");
  const [notice,setNotice]=useState("");
  const [busy,setBusy]=useState(false);
  const [loading,setLoading]=useState(true);

  const [name,setName]=useState(t("审批后发布"));
  const [specText,setSpecText]=useState(()=>sampleSpec(agents[0]?.name ?? "writer"));
  const [form]=Form.useForm<{name:string;spec:string}>();

  const current=useMemo(
    ()=>definitions.find((item)=>item.id===selected) ?? null,
    [definitions,selected],
  );

  const reload=useCallback(async()=>{
    try{
      const page=await api.workflowDefinitions();
      setDefinitions(page.items);
      setSelected((prev)=>prev||page.items[0]?.id||"");
    }catch(err){onError(err);}
    finally{setLoading(false);}
  },[onError]);

  useEffect(()=>{void reload();},[reload]);

  useEffect(()=>{
    if(!current) { setMermaid(""); setExecutions([]); return; }
    let stale=false;
    api.workflowDiagram(current.id)
      .then((body)=>{ if(!stale) setMermaid(body.mermaid); })
      .catch((err)=>{ if(!stale) onError(err); });
    api.workflowExecutions(current.id)
      .then((page)=>{ if(!stale) setExecutions(page.items); })
      .catch((err)=>{ if(!stale) onError(err); });
    return ()=>{ stale=true; };
  },[current,onError]);

  async function validate(){
    setNotice("");
    try{
      const result=await api.validateWorkflowSpec(JSON.parse(specText) as Record<string,unknown>);
      setNotice(t("校验通过：{0} 个节点、{1} 条边",result.node_count,result.edge_count));
    }catch(err){onError(err);}
  }

  async function create(){
    setBusy(true);
    setNotice("");
    try{
      const spec=JSON.parse(specText) as Record<string,unknown>;
      const created=await api.createWorkflowDefinition({name:name.trim()||"workflow",spec});
      setName(t("审批后发布"));
      await reload();
      setSelected(created.id);
      setNotice(t("已保存定义，版本 {0}",created.version));
    }catch(err){onError(err);}
    finally{setBusy(false);}
  }

  async function remove(item:WorkflowDefinition){
    setBusy(true);
    try{
      await api.deleteWorkflowDefinition(item.id);
      if(selected===item.id) setSelected("");
      await reload();
    }catch(err){onError(err);}
    finally{setBusy(false);}
  }

  async function run(item:WorkflowDefinition){
    setBusy(true);
    try{
      const parsed=JSON.parse(runInput||"{}") as Record<string,unknown>;
      const started=await api.runWorkflow(item.id,parsed);
      setDetail(await api.workflowExecution(started.id));
      setExecutions((await api.workflowExecutions(item.id)).items);
    }catch(err){onError(err);}
    finally{setBusy(false);}
  }

  async function refreshDetail(id:string){
    try{ setDetail(await api.workflowExecution(id)); }
    catch(err){onError(err);}
  }

  async function decide(approved:boolean){
    if(!detail) return;
    setBusy(true);
    try{
      setDetail(await api.approveWorkflowExecution(detail.id,{approved,reason:t("界面审批")}));
      if(current) setExecutions((await api.workflowExecutions(current.id)).items);
    }catch(err){onError(err);}
    finally{setBusy(false);}
  }

  async function resume(id:string){
    setBusy(true);
    try{
      setDetail(await api.resumeWorkflowExecution(id));
      if(current) setExecutions((await api.workflowExecutions(current.id)).items);
    }catch(err){onError(err);}
    finally{setBusy(false);}
  }

  const definitionColumns:TableColumnsType<WorkflowDefinition>=[
    {title:t("名称"),dataIndex:"name",key:"name",ellipsis:true},
    {title:"v",dataIndex:"version",key:"version",width:52},
    {title:t("更新时间"),dataIndex:"updated_at",key:"updated_at",width:150,
      render:(value:string)=><span className="muted small">{time(value,language)}</span>},
    {title:"",key:"actions",width:96,align:"right",
      render:(_,item)=><Space size={0}>
        <Tooltip title={t("运行")}>
          <Button size="small" type="text" icon={<PlayCircleOutlined/>} aria-label={t("运行")}
            disabled={busy||!item.enabled} onClick={()=>{
              setSelected(item.id);
              setActiveTab("execution");
            }}/>
        </Tooltip>
        <Popconfirm title={t("删除这个定义？")} onConfirm={()=>void remove(item)}>
          <Button size="small" type="text" danger icon={<DeleteOutlined/>} aria-label={t("删除")} disabled={busy}/>
        </Popconfirm>
      </Space>},
  ];

  const executionColumns:TableColumnsType<WorkflowExecutionDetail>=[
    {title:t("状态"),dataIndex:"status",key:"status",width:140,
      render:(value:string)=><Tag color={statusColor(value)}>{value}</Tag>},
    {title:t("进度"),dataIndex:"step",key:"step",width:80,
      render:(value:number,item)=><span>{value} {t("步")}{item.current_node?` · ${item.current_node}`:""}</span>},
    {title:t("开始"),dataIndex:"created_at",key:"created_at",width:150,
      render:(value:string)=><span className="muted small">{time(value,language)}</span>},
    {title:"",key:"actions",width:72,align:"right",
      render:(_,item)=><Button size="small" type="text" onClick={()=>void refreshDetail(item.id)}>{t("详情")}</Button>},
  ];

  return <div className="workspace-page">
    <Tabs className="workspace-tabs" activeKey={activeTab} onChange={setActiveTab}
      tabBarExtraContent={activeTab==="definitions"
        ? <Button size="small" type="text" icon={<ReloadOutlined/>} aria-label={t("刷新")}
          onClick={()=>void reload()}/>
        : undefined}
      items={[
      {key:"definitions",icon:<Workflow className="workspace-tab-icon" aria-hidden="true"/>,label:t("工作流定义"),
        children:<div className="workspace-tabs-pane">
        <Table<WorkflowDefinition> rowKey="id" size="small" columns={definitionColumns}
          dataSource={definitions} loading={loading} pagination={false} scroll={{x:480}}
          rowClassName={(item)=>item.id===selected?"row-selected":""}
          onRow={(item)=>({onClick:()=>setSelected(item.id)})}
          locale={{emptyText:<Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有工作流定义。")}/>}}/>
      </div>},
      {key:"create",icon:<FilePlus className="workspace-tab-icon" aria-hidden="true"/>,label:t("新建工作流"),children:<Card size="small">
        <Form form={form} layout="vertical">
          <Form.Item label={t("名称")}>
            <Input value={name} onChange={(event)=>setName(event.target.value)} placeholder={t("例如：周报生成")}/>
          </Form.Item>
          <Form.Item label={t("定义（JSON）")} extra={t("节点：agent / tool / branch / loop / approval / noop。并行=一个节点出两条边，汇聚=两条边进一个节点。")}>
            <Suspense fallback={<Input.TextArea rows={18} value={specText}
              onChange={(event)=>setSpecText(event.target.value)} spellCheck={false} className="mono"/>}>
              <WorkflowJsonEditor value={specText} onChange={setSpecText}/>
            </Suspense>
          </Form.Item>
        </Form>
        <Space>
          <Button icon={<Check size={18} strokeWidth={1.75}/>} onClick={()=>void validate()}>{t("只校验")}</Button>
          <Button type="primary" icon={<Save size={18} strokeWidth={1.75}/>} loading={busy}
            onClick={()=>void create()}>{t("保存定义")}</Button>
        </Space>
        {notice&&<Alert style={{marginTop:12}} type="success" showIcon message={notice}/>}
      </Card>},

      {key:"execution",icon:<CirclePlay className="workspace-tab-icon" aria-hidden="true"/>,label:t("执行"),children:<Card size="small" title={current?t("执行「{0}」",current.name):t("执行")}>
          <div className="stack">
            <Select aria-label={t("工作流定义")} placeholder={t("工作流定义")}
              value={current?.id} onChange={setSelected}
              options={definitions.map((item)=>({value:item.id,label:item.name}))}/>
            <Input.TextArea rows={2} value={runInput} onChange={(event)=>setRunInput(event.target.value)}
              placeholder='{"topic": "本周进展"}' style={{fontFamily:"ui-monospace, monospace",fontSize:12}}/>
            <Space wrap>
              <Button type="primary" icon={<PlayCircleOutlined/>} disabled={!current?.enabled||busy}
                onClick={()=>current&&void run(current)}>{t("运行一次")}</Button>
              <span className="muted small">{t("输入就是 DSL 里的 {{input.*}}")}</span>
            </Space>
            {mermaid?<pre className="workflow-diagram">{mermaid}</pre>:null}
            <Table<WorkflowExecutionDetail> rowKey="id" size="small" columns={executionColumns}
              dataSource={executions} pagination={false} scroll={{x:520}}
              locale={{emptyText:<Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("还没有执行记录。")}/>}}/>
          </div>
        </Card>},
    ]}/>

    <Modal open={Boolean(detail)} width={760} footer={null} title={t("执行详情")}
      onCancel={()=>setDetail(null)}>
      {detail&&<div className="stack">
        <Descriptions size="small" column={3} items={[
          {key:"status",label:t("状态"),children:<Tag color={statusColor(detail.status)}>{detail.status}</Tag>},
          {key:"step",label:t("已完成步数"),children:detail.step},
          {key:"node",label:t("当前节点"),children:detail.current_node ?? "—"},
        ]}/>
        {detail.error_code&&<Alert type="error" showIcon message={detail.error_code} description={detail.error_message}/>}
        {detail.approval&&<Alert type="warning" showIcon message={t("等待人工审批")}
          description={detail.approval.ask}
          action={<Space>
            <Button size="small" type="primary" disabled={busy} onClick={()=>void decide(true)}>{t("批准")}</Button>
            <Button size="small" danger disabled={busy} onClick={()=>void decide(false)}>{t("拒绝")}</Button>
          </Space>}/>}
        <Space>
          <Button size="small" disabled={busy||detail.status!=="running"} onClick={()=>void resume(detail.id)}>
            {t("续跑")}
          </Button>
          <Button size="small" onClick={()=>void refreshDetail(detail.id)}>{t("刷新")}</Button>
        </Space>
        <pre className="workflow-diagram">{JSON.stringify({nodes:detail.node_outputs,output:detail.output},null,2)}</pre>
      </div>}
    </Modal>
  </div>;
}
