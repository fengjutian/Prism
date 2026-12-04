# MBTI 人设（16 型档案 + 28 题测评）

挑一个人设类型（或者先做 28 题测出来），它就变成一个能直接对话的 Agent。

这是从 [Octop](https://github.com/octop) 搬来的能力（MIT，见 [Octop 许可](#octop-许可)）：
Octop 的 `infra/agents/persona` 提供 16 型档案，`api/routers/mbti` 提供 28 题问卷与打分。

## 解决什么

Agent 模板目录（[agent-templates.md](agent-templates.md)）给的是**职能**——「后端架构师」
「GIS 分析师」，正文来自磁盘上的角色定义。

MBTI 人设给的是**性格**——INTJ 建筑师、INFP 调停者，正文来自内置的 16 型档案。
两者是**并列**的两条创建入口，不是替代关系：

- 模板正文 = 一份角色定义（Markdown）；
- 人设正文 = 一份档案渲染出来的性格描述（Markdown）。

## 怎么用

### 接口

| 接口 | 说明 |
|---|---|
| `GET /api/v1/personas` | 16 型档案列表（`{"personas": [...], "total": 16}`） |
| `GET /api/v1/personas/{code}` | 单型详情；不存在返回 **404** |
| `GET /api/v1/personas/{code}/preview?agent_name=` | 渲染后的人设正文（预览，不落库） |
| `POST /api/v1/personas/{code}/instantiate` | 按人设创建 Agent（需 `write:agents`） |
| `GET /api/v1/personas/test/questions` | 28 道题（中英双语） |
| `POST /api/v1/personas/test/score` | 打分，返回代号与对应档案 |

读取类接口要 `read` 权限；创建 Agent 要 `write:agents`。

### 每型档案包含什么

- `code` / `name_zh` / `name_en` / `nickname_zh`：代号、中英文名与民间昵称；
- `summary_zh` / `summary_en`：一句话简介；
- `descriptors_zh` / `descriptors_en`：描述词；
- `dimensions`：`ei` / `sn` / `tf` / `jp` 四个维度，每个是 `[极点字母, 百分比]`
  （百分比落在 50-85）；
- `behavior`：行为映射，6 个英文串 + 6 个中文串（回答风格、日常闲聊、冲突处理、
  创造力、情绪处理、规划方式）；
- `color` / `symbol`：界面配色与装饰符号。

### 创建 Agent

```bash
curl -X POST http://localhost:8000/api/v1/personas/INTJ/instantiate \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"name":"我的架构顾问","description":"只谈架构，不要寒暄"}'
```

body 可覆盖 `name` / `description` / `model`，并带上 `skill_names` / `secret_names`：

| 字段 | 约束 |
|---|---|
| `name` | ≤ 120 字符 |
| `description` | ≤ 2000 字符 |
| `model` | ≤ 120 字符 |
| `skill_names` / `secret_names` | 各 ≤ 20 项，且必须都已存在（否则 422） |

返回 `{"agent": {...}, "truncated": bool, "system_prompt_max_chars": int}`。
`truncated` 表示人设正文超出 system prompt 上限被截断，`system_prompt_max_chars`
是这次用的上限值（界面把它直接说清楚）。

`description` 会被**追加到人设正文末尾**（自定义段落），同时也写进 Agent 的
description 字段——用户写的要求不会被人设正文盖掉。

创建走的是**普通 Agent 的创建路径**：建完存 v1、写审计（`agent.create`，detail 里带
`persona: <code>`）。

### 测评

问卷 28 题 = 4 个维度 × 7 题，每题强制二选一：

| 维度 | A 极 | B 极 |
|---|---|---|
| EI | E（外向） | I（内向） |
| SN | S（实感） | N（直觉） |
| TF | T（思考） | F（情感） |
| JP | J（判断） | P（感知） |

```bash
curl -X POST http://localhost:8000/api/v1/personas/test/score \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"answers": {"1": "A", "2": "B", "...": "A"}}'
```

返回 `{"code": "INTJ", "profile": {...}, "dimensions": {...}}`。

打分规则：

- 每个维度把 7 题的选项累加到两个极点上，**票多的一极**决定该维度的字母；
- 四个维度依次拼起来就是四字母代号；
- **平局裁决**：两个极点票数相同时，取**题序在前的那一极**（A 选项对应的那一极：
  E / S / T / J）。问卷顺序是固定的，所以同一份答案永远得到同一个结果——
  不能靠随机；
- 题号不存在（不在 1-28）或选项不是 A/B 时返回 **422**，不静默丢弃：否则用户
  以为答了 28 题，实际只有一部分被算了进去。

## 数据从哪来

全部移植自 Octop（MIT）：

| 本项目 | Octop 原始路径 | 移植时改了什么 |
|---|---|---|
| `backend/app/services/persona/mbti_profiles.py` | `src/octop/infra/agents/persona/mbti_profiles.py` | 只改注释与文档字符串（统一成中文），**16 型档案的数据一栏未动** |
| `backend/app/services/persona/loader.py` | `src/octop/infra/agents/persona/loader.py` | 渲染文案改成中文（上游渲染英文行为串，本项目界面是中文的） |
| 28 题题库（在 `mbti_profiles.py` 里） | `src/octop/api/routers/mbti.py` | 只改注释与文档字符串，**题目与选项一栏未动**；打分算法按本项目的规格重写（平局有确定裁决） |

Octop 的 `mbti.py` 路由还有一套「按 MBTI 代号切 Agent」的做法（`X-Octop-Agent-Id`
头 + `config_json.persona`），那套依赖 Octop 的 workspace 抽象与多 Agent 运行时，
搬不动，也没有必要——见下面的边界。

## 边界（不做什么）

- **不做运行时切换人设**。本版**刻意不给 `agents` 表加 `persona_mbti` 列**：
  人设只在**创建那一刻**生效，创建出来之后它就是一个**普通 Agent**——可编辑、
  可存版本、可绑技能与凭据、可被 `spawn_subagent` 派活。
  运行时切换人设是另一回事（要处理重载、SOUL.md 重生成、并发），不在这一版里。
- **不改数据库 schema**。这一版不新增任何表或列——16 型档案是随代码发布的**内容**，
  不是租户数据。
- **不做档案编辑**。16 型档案是只读的；想改就改本仓库里的副本（上游更新时再同步）。
- **不承诺测评的科学性**。这是 28 题的趣味测评，不是临床量表；
  打分规则（尤其平局裁决）简单明了，别当诊断用。
- **本版不做市场发布**。跟模板一样，人设是随代码发布的内容，不在租户之间流通。
  专家市场发布已立项为 V1.2（人设是否进入包格式随该立项一起定），见
  [planned-backlog.md](../planning/planned-backlog.md) §5。

## 验证

- `backend/tests/agents/test_persona.py`：37 条，覆盖
  档案完整性（16 型齐全、代号唯一、四个维度都是合法的 `[字母, 百分比]` 且百分比在
  50-85、主导极点与代号一致）、题库（28 题、每个维度 7 题）、
  渲染（包含该型名字与中文行为串、三个占位符被替换、正文里的花括号不会炸掉渲染）、
  接口（列表 / 详情 / 预览 / 404 / 401 / 权限 / 参数校验）、
  创建 Agent（真的落库、存了 v1、写了审计、`system_prompt_max_chars` 正确、
  超长截断有显式上报、用户写的描述没被人设正文盖掉）、
  打分（全 A / 全 B 得到确定代号、非法题号与非法选项 422、平局取题序在前的一极）。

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

许可全文见 `Octop/LICENSE`。凡是从 Octop 移植的代码，文件顶部都写明了来源与
MIT 归属（`backend/app/services/persona/mbti_profiles.py`、
`backend/app/services/persona/loader.py`）。
