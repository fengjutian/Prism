# 用量报表 XLSX 导出

在用量页按当前时间范围和时间粒度导出 XLSX。接口 `GET /api/v1/usage/export?days=30&bucket=day` 复用用量时间序列的权限、租户隔离和 UTC 分桶，导出运行次数、工具调用、字符数、错误数、平均耗时，以及 **token 与金额**（`输入 token` / `输出 token` / `金额（币种）` / `计费覆盖率`）。金额与覆盖率的口径见 [cost-accounting.md](cost-accounting.md)：覆盖率低于 100% 时金额是下限，不是全部花费。空窗口保留补零行。

从 Octop `3935f843` 的 `src/octop/api/common/usage_xlsx.py` 移植表头冻结和列宽计算。验收时用 Excel 或 openpyxl 打开文件，核对工作表数据与相同筛选条件的时间序列一致。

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
