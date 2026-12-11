# 技能管理工具（skill-manager）

让 Agent 通过对话管理**当前租户**的技能：查市场、看来源、装技能、列技能、删技能。

移植自 Octop 的 skill-manager 技能（MIT License, Copyright (c) Octop contributors），
原始路径：`src/octop/infra/agents/builtin_skills/skill-manager/`。

## 1. 形态：脚本变成了平台工具

Octop 的 skill-manager 是**一个技能 + 一个脚本**：

```bash
python "{{OCTOP_BUILTIN_SKILLS}}/skill-manager/scripts/manage_skills.py" install "<source>"
```

脚本跑在隔离容器里，直接操作工作区的 `skills/` 目录。

我们把它改成**一组平台内置工具**：

| 工具 | 作用 | 写操作 |
| --- | --- | --- |
| `skill.search` | 在技能市场里搜索可安装的技能包 | 否 |
| `skill.inspect` | 检查来源：里面有哪些技能、名字与体积 | 否 |
| `skill.install` | 从来源安装到当前租户 | 是 |
| `skill.list` | 列出当前租户已安装的技能 | 否 |
| `skill.remove` | 删除一个技能（按名称） | 是 |

**为什么改**——不是偷懒，是安全边界决定的：

- **脚本方案要把 API Key 注入容器**。容器是隔离的，但凭据进容器就多了一条泄露路径，
  而凭据泄露等于整个租户沦陷。
- **工具方案没有任意命令执行面**。模型能做的只有「装一个技能 / 删一个技能」，
  具体动作由后端代码决定，走的是和前端一样的服务层，所以「同名不覆盖」、
  「被 Agent 引用就删不掉」这些规则天然一致。

搬过来的是 Octop 脚本里**取来源与安全解包**那一层
（`_safe_relative` / `_extract_zip` / `_extract_tar` / `_download` / `_clone` /
`_github_source` / `_skill_roots` / `_validate_tree`），
文件系统的安装/卸载/回收站那一层没有搬——我们没有「工作区 skills 目录」这个概念。

## 2. 来源能是什么

| 来源 | 写法 | 说明 |
| --- | --- | --- |
| 技能市场条目 | `skillhub:<id>` | 平台自己的市场，用 `skill.search` 找 |
| 单文件 / ZIP / TAR | `https://…/skill.zip` | 里面有 `SKILL.md` 就算一个技能 |
| git 仓库 | `git+https://…` 或以 `.git` 结尾 | 技能在子目录时用 `subpath` |
| GitHub 页面 | 仓库页 / `tree/<ref>/<子目录>` / 指向 `SKILL.md` 的 `blob` 地址 | 平台自己换算成浅克隆 + 子目录 |

一个来源里可以有多个技能（仓库里有多个 `SKILL.md`），会一次装多个。

## 3. 安全边界

这一节的每一条都是**搬过来以后必须重新收紧**的——Octop 的脚本跑在隔离容器里，
我们跑在后端进程里，边界不一样。

- **不接受本地路径**。模型能让后端去读服务器上的任意路径，那是越权，不是「装技能」。
  本地目录只作为内部实现存在（市场条目、解包后的临时目录）。
- **默认拒绝内网地址**。模型给的 URL 可能指向回环、内网服务或云元数据地址
  （`169.254.169.254`）。`_assert_public_url` 拦掉私有网段、回环、链路本地与保留地址；
  **重定向之后重新检查**（否则 `http://x/ → http://127.0.0.1/` 就绕过去了）。
  自托管内网场景用 `SKILL_SOURCE_ALLOW_PRIVATE_HOSTS=1` 显式放开。
- **地址里不能带用户名密码**。
- **解包有上限**：文件数 200、解开后 64 MB、下载 64 MB；
  归档里的符号链接、路径穿越（`../`）、异常压缩比（>1000:1）一律拒绝。
- **技能包不允许可执行文件**（沿用既有的后缀白名单）。
- **安装 = 部署内容，不代表内容通过安全审计**。技能正文里的步骤仍会被模型执行。

## 4. 治理姿态

- **默认不注册**（`SKILL_MANAGER_TOOLS_ENABLED=false`）：这一组工具要往外网取东西、
  会写数据库，属于执行能力——平台不替所有人默认开一个。
  配置打开后工具会被注册（`enabled=true`），但**策略仍然 deny-by-default**：
  还得在策略页放行，模型才看得到它们。注册 ≠ 能用。
- 内置技能 `skill-manager`（`backend/app/builtin_skills/skill-manager/SKILL.md`）
  **与工具同开关**：工具没注册就不播种技能正文——给模型一段指令、
  却让它去调不存在的工具，只会让它反复尝试一个没有的工具。
- **新装的技能不绑定任何 Agent**。要生效还得在 Agent 里绑定它——技能指令是运行时
  拼进系统提示词的。

## 5. 安装链复用

外部来源的技能走的是和技能包**同一套**安装逻辑
（`skill_package.install_from_directory`）：同一份 `SKILL.md` 解析、
同一份资源后缀白名单、同一套资源落盘、同一个 409 冲突。

区别只有 `Skill.package_source` 的前缀：

| 前缀 | 含义 | 在「已安装技能包」列表里 |
| --- | --- | --- |
| `hub:<id>` | 从技能市场装的 | 是 |
| `url:<地址>` / `git:<地址>` | 从外部来源装的 | 否（仍可在「技能」页管理、删除） |
| `builtin:<name>` | 平台自带 | 否（重启会重新播种） |

## 6. 实现位置

| 内容 | 位置 |
| --- | --- |
| 来源获取与安全解包 | `backend/app/services/skills_catalog/skill_source.py` |
| 工具定义与执行 | `backend/app/services/tooling/builtin/skills.py` |
| 网关接线 | `backend/app/services/tooling/core/gateway.py` |
| 安装链复用 | `backend/app/services/skills_catalog/skill_package.py`（`install_from_directory`） |
| 工具播种 | `backend/app/services/skills_catalog/builtin_skills.py`（`ensure_skill_tools`） |
| 内置技能正文 | `backend/app/builtin_skills/skill-manager/SKILL.md` |
| 配置 | `SKILL_MANAGER_TOOLS_ENABLED`（默认 false）、`SKILL_SOURCE_ALLOW_PRIVATE_HOSTS`（默认 false） |

## 7. 测试

`backend/tests/skills/test_skill_manager.py` 覆盖：

- SSRF 防护：回环 / 私网 / 云元数据地址 / 带凭证的地址 / 非 http 协议全部被拒；
  公网 IP 放行；显式开关能放开内网；
- 解包安全：路径穿越、符号链接、文件数超限、缺文件头字段；
- 来源收集：ZIP 地址 → 候选技能；市场条目 → 候选技能；未知条目 404；
  **本地路径被拒**；
- 工具行为：**默认不注册**（配置开关关着时，播种不会带出任何 `skill.*` 工具）；
  注册后仍需策略放行才可见；幂等；
  list / search / inspect / install / remove；
  **inspect 不写入**；install 不覆盖同名（409）；remove 遇引用报 409；
- 内置技能可被发现。

## 8. Octop 许可

本功能移植自 Octop（MIT License, Copyright (c) Octop contributors）：

- `src/octop/infra/agents/builtin_skills/skill-manager/SKILL.md` → `backend/app/builtin_skills/skill-manager/SKILL.md`
- `src/octop/infra/agents/builtin_skills/skill-manager/scripts/manage_skills.py` → `backend/app/services/skills_catalog/skill_source.py`（取来源与解包部分）

MIT License，详见 `Octop/LICENSE`。
