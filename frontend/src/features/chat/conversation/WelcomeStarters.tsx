import {Button} from "@prism/ui";
import {Sparkles} from "lucide-react";
import {usePreferences} from "../../../preferences/Preferences";
import type {Agent} from "../../../types";

const psychology = [
  [
    "梳理情绪",
    "最近一件事让我心烦。请先听我描述发生了什么，再用自己的话复述，问我有没有理解偏差。一次只问一个问题，陪我分清事实、当时的想法、身体感受和在意的需要。最后帮我写一句能表达感受的话，再选一个今天能做的小行动。",
  ],
  [
    "理解行为",
    "我明明想做好一件事，却总是拖到最后。请从最近一次具体经历问起，按时间还原准备开始、转去做别的事和临近截止时的感受。帮我比较任务不清、担心失败和精力不足这几种可能。设计一个十分钟内能开始的小尝试，约定怎样观察是否有帮助。",
  ],
  [
    "练习沟通",
    "我想拒绝一个请求，又担心伤感情。请先了解我们的关系、请求内容和我愿意承担的范围。给出温和、直接两种开场，然后扮演对方提出一次追问，让我练习回应。等我说完再指出哪些表达清晰，哪里可能被误解为我已经答应。",
  ],
  [
    "探索内在动机",
    "我想弄清自己真正重视什么。请一次问一个问题，从一次让我投入的经历和一次让我疲惫的选择开始。帮我区分自己的期待、旁人的期待和现实约束。最后整理出几个可能的价值取向，让我自己排序，并选一件小事试着验证。",
  ],
  [
    "应对压力",
    "最近很多事情挤在一起，我想先找回一点余裕。请帮我把压力来源按今天必须处理、可以延后和需要别人协助分组。问我现在有多少时间和精力，陪我选一件可以减轻负担的小事。给一段具体的求助措辞，结束时再问问我的感受。",
  ],
  [
    "改善人际关系",
    "我和一个重要的人总因同一件事争执。请从最近一次对话入手，帮我分开双方说过的话和我推测的意思，找出气氛开始变化的时刻。示范一句不指责的开场、一个澄清问题和一个具体请求。也帮我准备在谈话升级时礼貌暂停的说法。",
  ],
];
const general = [
  [
    "理清思路",
    "我有一个还没想清楚的想法。先问我最想改变的现状，再逐步弄清它能帮到谁、手头有哪些材料、最大的限制是什么。一次只问一个关键问题。信息足够后，整理成一句目标、一份最小可行方案、仍待验证的假设和我今天就能迈出的第一步。",
  ],
  [
    "比较选择",
    "我在几个选项之间犹豫。请先了解选项、最在意的结果和不能接受的代价。用同一套标准比较收益、投入、风险和可逆性，标出缺少证据的地方。试着改变最重要的一个假设，看建议是否改变。最后给出有条件的推荐和决定前值得再问的问题。",
  ],
  [
    "制定计划",
    "我想把一个目标变成能执行的计划。先问我截止时间、可投入的精力和目前进展，再从验收标准倒排里程碑。每步写清需要的材料、预计耗时、依赖和完成信号。给出第一天的具体安排，再准备一份进度落后时可以缩减的清单。",
  ],
  [
    "寻找灵感",
    "我想围绕一个主题寻找灵感。请先确认受众、场合、资源和希望留下的印象。分别从实用、情感、反常识三个方向提出创意，每个方向写一个可展示的小样，说明亮点和最可能失败的地方。选两个最值得比较的版本，设计一次低成本试验。",
  ],
  [
    "复盘经历",
    "我想复盘一次经历。请先按时间梳理预期、关键决定、实际行动和结果，提醒我区分当时已知的信息与事后才知道的事。找出一次值得保留的做法和一次可以改变的选择，讨论各自的证据。最后写成下次遇到类似情况能使用的提醒清单。",
  ],
  [
    "学习新知识",
    "请先问我想学的主题、已有基础和准备用它解决的问题。用一个生活例子讲清核心概念，再换一个场景说明这个类比在哪里会失效。给我一道可以自己尝试的小题，等我回答后再反馈。最后根据我的误解安排下一步练习和复习要点。",
  ],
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
