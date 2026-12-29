# 工具目录（catalog）

> 对标对象：Octop 的 `tool_catalog.py`（只按类分组；本仓功能清单里长期是
> 🟡「工具目录（catalog）概念没有」——见 `docs/features/planning/octop-feature-inventory.md`）
> 状态：**已实现**（后端：目录 CRUD + 出厂目录 + 应用到 Agent + 审计；
> 开关 `TOOL_CATALOG_ENABLED` 默认关。启用后，工具页支持浏览、新建、删除自定义目录和应用目录。）
> 目标版本：缺口补齐 W4（设计稿见 [gap-closing-plan.md](../planning/gap-closing-plan.md) §6.2）

## 1. 问题

工具是「按名字启用」的：Agent 要用哪个工具，就在 `policy_rules` 里逐个放行。

结果就是——想给一个 Agent 配一套「研发工具」，得逐条写放行规则；
换个 Agent 再配一遍；工具增减时规则表也跟着长。没有「一组工具」这个概念。

## 2. 根因

不是「缺一个分类字段」，而是**治理链与配置链混在了一起**。

仓库里工具能不能被调，是 `PolicyEngine`（`backend/app/services/governance/policy.py`）
按策略判的；策略是**治理**问题（谁配的、审没审、能不能越权）。
而「这个 Agent 用哪些工具」是**配置**问题（这次干活用哪几把工具）。

把两者塞进一张表，于是配置无法成组表达。

## 3. 方案

### 3.1 目录只是「工具名的有序集合 + 一句描述」

新表 `tool_catalogs`（`id/name/description/is_builtin`）
与 `tool_catalog_items`（`catalog_id/tool_name/position`）。

**目录不引入任何新的执行语义、不改治理链。** 应用目录时它做的事就是
把一批工具名写进 `agents.tool_names`——与 `agents.skill_names` 同构。
运行时仍然是原来那条路：

    Agent 绑定了哪些工具 → 工具网关校验 → 审计 → 执行

### 3.2 两道闸

`backend/app/services/agents/tools/run_tools.py` 的 `available_tool_specs()` 按策略和使用范围筛选工具。

1. **策略**（`PolicyEngine`）——能不能调，治理问题；
2. **绑定**（`agents.tool_names`）——用哪些工具，配置问题。

工具网关在实际调用时再次校验，防止已撤销的权限继续生效。

### 3.3 使用范围与授权联动

| tool_scope | 生效范围 |
| --- | --- |
| `all_allowed` | 全部符合策略和运行条件的工具 |
| `allowlist` | 仅限 `tool_names` 中符合条件的工具，空列表表示没有可用工具 |
| `none` | 禁用工具，保留绑定记录 |

迁移 `da71cf023be9` 把原有空列表映射到 `all_allowed`，非空列表映射到 `allowlist`。要退回旧版，先处理禁用状态和空白名单，避免回退扩大权限。

工具中心放行时，具备策略和 Agent 编辑权限的用户可同步补齐指定列表。单次请求中的授权和绑定一起提交。撤销授权保留绑定。仅补齐绑定使用 `bind_only=true`，服务端重新核对授权，拒绝的工具不会被重新放行。传入 `bind=false` 可仅修改策略。

在 Agent 编辑页点击「检查能力与模板」，查看缺失工具、依赖、技能和模板版本。用户可以分别更新未自定义字段、补齐工具或添加已启用的技能。保存前可取消。关联模板使用手动同步，旧 Agent 可按唯一同名模板关联。任务页的检查只作提示，最终执行还要满足工作目录、会话和审批约束。

### 3.4 不存在的工具名 → 422

建目录 / 应用目录 / 直接改 Agent 时，引用了注册表里没有的工具名一律 **422**，
不静默忽略：静默忽略会让「目录里少了一个工具」永远没人知道。

### 3.5 出厂目录

内置「研发 / 数据 / 办公 / 通用」四个目录，随代码发布
（照 `backend/app/services/skills_catalog/builtin_skills.py` 的做法，不做 Alembic 迁移）。

播种只挑**注册表里此刻存在**的工具名：某个内建工具下线时，
不该让整个播种失败——那个目录少一项，其余照常。

### 3.6 接口

| 方法 | 路径 | 权限 |
| --- | --- | --- |
| GET | `/api/v1/tool-catalogs` | `read` |
| POST | `/api/v1/tool-catalogs` | `write:policy` |
| POST | `/api/v1/tool-catalogs/{id}/apply` | `write:agents` |
| DELETE | `/api/v1/tool-catalogs/{id}` | `write:policy` |

`apply` 是**覆盖**语义：绑定后该 Agent 的工具集就是目录里的这批工具。
应用目录会改 Agent 的行为，所以单独留审计 `tool_catalog.apply`。

## 4. 边界

- **默认关闭**：`TOOL_CATALOG_ENABLED=false` 时端点返回 404；
- **出厂目录不可删**（422）：它随代码发布，删了下次启动又会回来；
- **租户隔离**：目录是租户作用域的行，A 租户建的目录 B 租户看不到；
- **目录不改变策略**：目录里有的工具如果策略不放行，模型依然看不到它——
  目录只是**再叠一层**，不能绕过治理；
- **目录不是权限集**：它不授予任何权限。真正的授权在 `policy_rules`；
- Agent 版本历史可以恢复提示词和技能等配置。恢复版本不会改变工具绑定、使用范围或策略授权。

## 5. 明确不做

- **不做目录继承 / 嵌套目录**：目录就是一组工具名，没有层级；
- **不做目录级策略**：目录不携带策略，策略永远在 `policy_rules` 里；
- **不做「目录模板 + 实例」两段式**：一份目录就是一份目录；
- **不做工具的参数 schema 覆写**：目录只管「哪些工具」，不管「怎么调」；
- **不做按目录自动放行策略**：那是治理的事，本仓刻意不合并。
