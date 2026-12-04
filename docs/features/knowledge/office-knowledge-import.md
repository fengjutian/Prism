# 从 Octop 移植 Office 知识库解析

复用 Octop `3935f843` 的 `src/octop/infra/knowledge/parse.py` 中 DOCX 段落遍历与 XLSX 行格式化逻辑，接入现有知识库 multipart 上传、切块和检索流程。源代码遵循 Octop 根目录 MIT 许可证，随仓库保留版权和许可文本。

- DOCX 按文档顺序提取正文和表格段落，跳过重复的 `mc:Fallback`。嵌入的 `altChunk` 不在本次范围内。
- XLSX 按工作表提取单元格，以制表符分隔列，读取公式缓存值。只支持 `.xlsx`，不支持旧版 `.xls`。
- 延续上传的权限和大小限制，额外限制 Office ZIP 的解压体积和工作表遍历量。空文件或损坏文件返回现有解析错误，解析成功后才写入知识库。
- 验收覆盖上传入口、DOCX 正文及表格、多个工作表及损坏文件。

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
