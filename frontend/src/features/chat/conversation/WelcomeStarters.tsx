import {Button} from "@prism/ui";
import {Sparkles} from "lucide-react";
import {usePreferences} from "../../../preferences/Preferences";
import type {Agent} from "../../../types";

const psychology = [
  ["梳理情绪", "最近有件事让我心烦，能陪我理清自己的感受吗？"],
  ["理解行为", "明明很想做好一件事，为什么我总是拖到最后？"],
  ["练习沟通", "我想拒绝别人的请求，又怕伤感情。可以陪我练习一下吗？"],
  ["探索内在动机", "我想弄清楚自己真正想要什么，可以从几个问题开始吗？"],
  ["应对压力", "最近事情很多，我想找一个今天就能尝试的减压方法。"],
  ["改善人际关系", "我和一个重要的人总是因为同一件事争执，能帮我梳理一下吗？"],
];
const general = [
  ["理清思路", "我有个想法还不太清晰，请一次问我一个问题，帮我理清思路。"],
  ["比较选择", "我在几个选项之间犹豫，请帮我找出最值得考虑的因素。"],
  ["制定计划", "我想把一个目标拆成具体步骤，请先问我目标和时间安排。"],
  ["寻找灵感", "请围绕我的主题提出三个不同方向的想法，并各举一个例子。"],
  ["复盘经历", "我想回顾最近的一次经历，请帮我总结收获和下次可以改进的地方。"],
  ["学习新知识", "请先问我想学什么，再用日常生活中的例子解释核心概念。"],
];
const colors = ["#DBEAFE", "#E0E7FF", "#EDE9FE", "#CFFAFE", "#DCFCE7", "#FEF3C7"];

export function WelcomeStarters({
  agent,
  input,
  setInput,
}: {
  agent: Agent;
  input: string;
  setInput: (value: string) => void;
}) {
  const {t} = usePreferences();
  const custom = agent.quick_prompts?.length ? agent.quick_prompts : null;
  const examples = /^(心理学家|psychologist)$/i.test(agent.name.trim()) ? psychology : general;
  const items: NonNullable<Agent["quick_prompts"]> =
    custom ??
    examples.map(([title, prompt], index) => ({title: t(title), prompt: t(prompt), color: colors[index]}));
  return (
    <div className="chat-quick-prompts" role="group" aria-label={t("快捷提示")}>
      {items.map((item) => (
        <Button
          key={item.title + item.prompt}
          type="button"
          className="chat-quick-prompt"
          style={item.color ? {background: item.color} : undefined}
          title={item.prompt}
          onClick={() => setInput(input.trim() ? `${input}\n${item.prompt}` : item.prompt)}
        >
          <Sparkles size={13} aria-hidden="true" />
          <span>{item.title}</span>
        </Button>
      ))}
    </div>
  );
}
