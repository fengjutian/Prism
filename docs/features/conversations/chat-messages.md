# 对话消息区（气泡 + Markdown 渲染）

> 实现说明。前端文件：`frontend/src/features/chat/messages/ChatMessages.tsx`（气泡）、
> `frontend/src/features/chat/messages/markdown.tsx`（Markdown 渲染器）、
> `frontend/src/features/chat/messages/chat-messages.css`（主题覆盖）。

## 现状（改造前）

消息区是手写的 div：`<div class="message user"><label>你</label><p>{content}</p></div>`。

由此带来三个问题：

1. **模型回复里的 Markdown 当纯文本显示**——`**已确认决策**` 会连星号一起显示，
   列表、表格、代码块全部塌成一行文本；
2. 没有头像、没有时间戳，看不出这条是谁说的、什么时候说的；
3. 模型还在跑的时候只能显示一个「…」，没有「正在生成」的语义。

`@chatscope/chat-ui-kit-react` 此前只用在输入框（`MessageInput`）上，
消息区这一半一直没接。

## 目标

用已经引入的 ChatScope 组件把消息区重做一遍：气泡结构交给组件库，
正文按 Markdown 渲染，视觉仍然走项目自己的主题变量。

## 设计

### 气泡结构

`ChatMessages.tsx` 用 ChatScope 的 `Message` / `Avatar` / `TypingIndicator`：

- `Message` 的 `model.direction` 区分 incoming（助手）与 outgoing（用户），
  `model.position`（single / first / normal / last）按同一方连续出现的情况算出来，
  用来决定圆角；
- 头像用项目自己的 `AgentAvatar`（DiceBear / 上传头像）与 `UserAvatar`，
  放进组件库的 `Avatar` 壳里；
- `Message.CustomContent` 承载正文；
- 组件库自带的 `MessageHeader` 负责「发送者 + 时间」。

**没有用组件库的 `MessageList`**：它的滚动容器把内容放在
`position:absolute` 且 `overflow:hidden` 的盒子里，滚动行为不受控。
滚动仍是项目自己的 `.messages` 容器（`overflow:auto`），
组件内容按需渲染，滚动位置由一个 effect 维护——
距离底部 120px 以内才自动跟随，用户往上翻时不会被抢走。

### Markdown 渲染

自持渲染器（`markdown.tsx`），不引第三方 Markdown 库，两个理由：

1. **模型输出是不可信内容**：全程不碰 `dangerouslySetInnerHTML`，
   一切都变成 React 元素，原始 HTML 只当普通文本显示；
2. **链接地址有白名单**：只放行 `http:` / `https:` / `mailto:` 与站内相对路径，
   `javascript:`、`data:` 这类协议降级成纯文本，不给可点击入口。

支持的语法：标题、粗体、斜体、删除线、行内代码、围栏代码块、
有序 / 无序列表（含嵌套）、引用、分割线、表格、链接、图片。
段落内的软换行按 GFM 规则转成 `<br>`。

用户消息按纯文本显示（`white-space:pre-wrap`），不解析 Markdown。

### 主题

组件库默认是蓝色系，`.chat-message-list .cs-message*` 覆盖成项目主题变量
（`--subtle` / `--accent-soft` / `--line` / `--accent`），明暗主题都跟着走。
组件库的基础样式由 `ChatMessages.tsx` 自己引入，保证覆盖样式一定排在它后面。

## 验收

- 助手回复里的 `**粗体**`、列表、表格、代码块按 Markdown 渲染，不再显示原始符号；
- 每条消息带头像与时间；用户消息在右、助手消息在左；
- 模型首个 token 到达前显示「正在思考…」，到达后显示流式正文并带运行中标记；
- 模型流式返回思考过程时，实时气泡里以独立折叠块显示，思考内容不混入最终正文；
- 思考过程会随最终助手消息落库（`messages.reasoning`），刷新或重新打开会话后仍显示在正文之前；交付失败被改写为失败提示时也保留；
- `javascript:` 链接不渲染成可点击锚点，`<script>` 只当文本显示；
- `vitest`：`markdown.test.tsx`（18 条）、`ChatMessages.test.tsx`（21 条）。

## 边界

- 不做消息编辑、重新生成、分支重发；
- 不做代码高亮（围栏代码块只标语言）；
- 不解析表格里的 HTML；
- 斜杠命令结果卡片、工具结果仍在消息流里，但渲染器与气泡无关（见 `toolRenderers.tsx`）。
