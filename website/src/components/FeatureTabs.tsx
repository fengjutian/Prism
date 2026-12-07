import { useState } from 'react';
import { Button } from './ui/button';
import { Bot, BrainCircuit, CalendarClock, Database, Network, ShieldCheck } from 'lucide-react';

interface Props {
  lang?: 'zh' | 'en';
}

const copy = {
  zh: {
    aria: '产品能力',
    chips: ['可持久化', '可治理'],
    eyebrow: 'OPEN AGENT WORKSPACE',
    items: [
      { id: 'agents', label: '智能体工作区', title: '从对话到交付，都在一个工作区', text: '统一管理会话、知识库、技能、记忆与产物。多 Agent 团队可以分工协作，运行过程持续可见。', image: '/screenshots/chat.png', icon: Bot },
      { id: 'governance', label: '安全治理', title: '默认拒绝，把每次工具调用置于策略之下', text: '工具注册、JSON Schema、策略引擎、审计与隔离执行组成完整治理链路，支持审批介入与可验证审计。', image: '/screenshots/approval.png', icon: ShieldCheck },
      { id: 'knowledge', label: '知识与记忆', title: '让上下文成为可管理的系统资产', text: '构建知识库、长期记忆与工作区搜索，让智能体获得准确、可追踪且可复用的业务上下文。', image: '/screenshots/knowledge.png', icon: BrainCircuit },
      { id: 'automation', label: '自动化运行', title: '编排可持久化、可恢复的 Agent 工作流', text: '定时任务、流式事件、断线续传与工作流 DSL，让一次对话扩展为稳定运行的自动化系统。', image: '/screenshots/cron.png', icon: CalendarClock },
    ],
  },
  en: {
    aria: 'Product capabilities',
    chips: ['Durable', 'Governed'],
    eyebrow: 'OPEN AGENT WORKSPACE',
    items: [
      { id: 'agents', label: 'Workspace', title: 'From conversation to delivery, in one workspace', text: 'Conversations, knowledge, skills, memory and artifacts live together. Multi-agent teams can divide work while the run stays visible.', image: '/screenshots/chat.png', icon: Bot },
      { id: 'governance', label: 'Governance', title: 'Deny by default, every tool call under policy', text: 'Tool registry, JSON schemas, policy engine, audit and isolated execution form one chain, with approvals exactly where they matter.', image: '/screenshots/approval.png', icon: ShieldCheck },
      { id: 'knowledge', label: 'Knowledge', title: 'Make context a managed system asset', text: 'Build knowledge bases, long-term memory and workspace search so agents get accurate, traceable and reusable business context.', image: '/screenshots/knowledge.png', icon: BrainCircuit },
      { id: 'automation', label: 'Automation', title: 'Orchestrate durable, resumable agent workflows', text: 'Scheduled jobs, streaming events, reconnect support and a workflow DSL turn one conversation into a dependable automation system.', image: '/screenshots/cron.png', icon: CalendarClock },
    ],
  },
};

export function FeatureTabs({ lang = 'zh' }: Props) {
  const t = copy[lang];
  const features = t.items;
  const [active, setActive] = useState(features[0].id);
  const current = features.find((item) => item.id === active) ?? features[0];

  return (
    <div className="feature-explorer">
      <div className="feature-tabs" role="tablist" aria-label={t.aria}>
        {features.map((item) => {
          const Icon = item.icon;
          return <Button key={item.id} role="tab" aria-selected={active === item.id} onClick={() => setActive(item.id)}><Icon size={18} />{item.label}</Button>;
        })}
      </div>
      <div className="feature-stage" role="tabpanel">
        <div className="feature-copy">
          <span className="eyebrow"><Network size={14} /> {t.eyebrow}</span>
          <h3>{current.title}</h3>
          <p>{current.text}</p>
          <div className="feature-chips"><span><Database size={15} /> {t.chips[0]}</span><span><ShieldCheck size={15} /> {t.chips[1]}</span></div>
        </div>
        <div className="product-shot"><img src={current.image} alt={lang === 'en' ? `${current.label} view` : `${current.label}产品界面`} /></div>
      </div>
    </div>
  );
}
