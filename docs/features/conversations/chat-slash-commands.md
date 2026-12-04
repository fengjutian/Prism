# 聊天斜杠命令

在已有会话的输入框中键入 `/` 可看到命令。候选来自服务端目录（`GET /slash/commands`），
取不到时回退到内置的 `/help`、`/new` 两条。可点击命令，或用方向键选择并按 Enter；
Escape 关闭候选列表。也可以输入完整命令后按发送。

**客户端命令**（在浏览器就地执行，不发消息给模型）：

- `/help` 显示可用命令；
- `/new` 为当前 Agent 创建并打开一个新会话；
- `/mode`、`/agent`、`/skills`、`/audit`、`/usage` 为切视图/切模式的快捷入口。

**服务端命令**（`POST /slash/execute`，结果渲染成卡片，不进 `messages` 表）：

- `/status` 当前会话与最近一次运行；
- `/memory` 当前 Agent 的长期记忆；
- `/compact` 立即压缩历史（会调一次模型，要求 `write:agents`）。

普通文本、带斜杠的路径和未知命令继续走现有消息流程；命令名大小写不敏感，
**可以带参数**（`/mode plan`；`/compact` 之后的参数会被忽略，暂无参数）。
模式参数不合法就不切模式，并给出用法。

结果卡片：`frontend/src/features/chat/slash/SlashResultCard.tsx`，换会话时清空。

命令在 Web 界面之外（webhook / IM 通道）只支持 `action="server"` 的命令：
客户端命令在通道里回「只能在 Web 界面使用」，写命令（`/compact`）同理。

前缀与命令文本识别移植自 Octop `3935f843` 的 `dashboard/src/pages/Chat/utils/slashText.ts`，候选菜单接入本项目的中英文与主题。

## Octop 许可

```text
MIT License

Copyright (c) 2026 Octop

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
