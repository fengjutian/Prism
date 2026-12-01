# 聊天斜杠命令

在已有会话的输入框中键入 `/` 可看到命令。可点击命令，或用方向键选择并按 Enter；Escape 关闭候选列表。也可以输入完整命令后按发送。

- `/help` 在输入框附近显示可用命令。
- `/new` 为当前 Agent 创建并打开一个新会话。

只有已支持的精确命令会被拦截，大小写不敏感。普通文本、带斜杠的路径和未知命令继续走现有消息流程。命令在浏览器执行，不会作为聊天消息发给模型。两条命令不接受参数。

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
