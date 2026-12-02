import {useCallback,useEffect,useState} from "react";
import {Button, Card, Empty, List, Space, Tag, Typography} from "../../shared/ui/kit";
import {api} from "../../api";
import type {Approval} from "../../types";
import {time} from "../../shared/format";
import {usePreferences} from "../../preferences/Preferences";

export function ApprovalPanel({onError,onChanged}:{onError:(err:unknown)=>void;onChanged?:()=>void}) {
  const {t,language}=usePreferences();
  const [items,setItems]=useState<Approval[]>([]);
  const [loading,setLoading]=useState(true);
  const [busy,setBusy]=useState(false);

  const reload=useCallback(async()=>{
    try { setItems((await api.approvals()).items); }
    catch(err) { onError(err); }
    finally { setLoading(false); }
  },[onError]);

  useEffect(()=>{ void reload(); },[reload]);

  async function decide(item:Approval,action:"approve"|"reject"){
    setBusy(true);
    try{
      if(action==="approve") await api.approve(item.id);
      else await api.reject(item.id,t("前端拒绝"));
      await reload();
      onChanged?.();
    }catch(err){onError(err);}
    finally{setBusy(false);}
  }

  return <div className="workspace-page">
    <Card size="small" title={t("人工审批")}
      extra={<Button onClick={()=>void reload()} disabled={busy}>{t("刷新")}</Button>}>
      <Typography.Paragraph type="secondary" style={{marginBottom:0}}>
        {t("标记了「需要审批」的工具，在真正执行前会停下来等人确认。 批准后工具执行，并从检查点续跑同一次运行；拒绝则把结果告诉模型，让它自行收尾。")}
      </Typography.Paragraph>
    </Card>

    <Card size="small" title={`${t("待审批")} · ${items.length}`}>
      <List loading={loading} dataSource={items} locale={{emptyText:
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("没有待审批的调用。")}/>}}
        renderItem={(item)=><Card className="approval-card" size="small" style={{marginBottom:12}}
          title={<b>{item.tool_name}</b>}
          extra={<Typography.Text type="secondary">{time(item.created_at,language)}</Typography.Text>}>
          <Space wrap style={{marginBottom:8}}>
            <Tag color="blue">
              {t("第")} {item.current_step != null ? item.current_step + 1 : 1}/{item.total_steps ?? 1} {t("步")}
              {item.current_step_title ? ` · ${item.current_step_title}` : ""}
            </Tag>
            {item.expires_at && <Tag color="orange">{t("截止")} {time(item.expires_at,language)}</Tag>}
          </Space>
          <pre className="approval-args">{JSON.stringify(item.arguments,null,2)}</pre>
          <Space wrap>
            <Button type="primary" disabled={busy} onClick={()=>void decide(item,"approve")}>
              {(item.current_step ?? 0) + 1 < (item.total_steps ?? 1)
                ? t("批准本步")
                : t("批准并执行")}
            </Button>
            <Button disabled={busy} onClick={()=>void decide(item,"reject")}>{t("拒绝")}</Button>
          </Space>
        </Card>}/>
    </Card>
  </div>;
}
