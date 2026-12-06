# Secret 管理与运行时替换

> 对标对象：Octop「凭据管理 / 工具安全注入」（V0.4 Enterprise）
> 状态：**已实现**（AES-256-GCM 存储、Agent 级绑定、`{{secret:NAME}}` 参数替换、审计留痕；
> 界面：侧栏「凭据」页可创建/轮换/删除，Agent 编辑器可绑定；P2 起支持 KMS 信封加密）
> 目标版本：V0.4

## 1. 问题

工具要调外部 API，就需要 token。之前只有两条路，都不好：

1. **写进工具定义或插件配置**——凭据变成普通配置，跟着代码/文档一起扩散；
2. **写进 Agent 的 system prompt**——模型能看到，也会出现在上下文与日志里。

两条路都让凭据进入了「可以随便读的地方」。

## 2. 根因

凭据需要三种不同的待遇，而之前的配置系统只有一种：

| 特性 | 普通配置 | 凭据 |
|---|---|---|
| 可读性 | 谁都能读 | **只写**（read 只返回元数据） |
| 变更影响 | 下次生效 | 需要轮换与版本 |
| 出现在日志/审计 | 可以 | **绝对不行** |

把 secret 当普通配置存，就等于把它交给所有能读配置的人。

## 3. 方案

### 3.1 只存密文，密钥不在库里

`SECRETS_KEY`（base64 的 32 字节）由运维注入，数据库里只存
`base64(nonce).base64(ciphertext)`。

- 算法 AES-256-GCM；
- AAD 绑定 `租户 + 名称`：把 A 租户的密文搬到 B 租户的同名条目下会解密失败，
  而不是悄悄生效；
- **没配密钥时写入返回 503**，不降级成明文。一次部署疏忽不该变成永久泄露。

同名再写一次就是轮换：不产生新行，`key_version` +1，`updated_at` 即轮换时间。

### 3.2 读接口只给元数据

`GET /api/v1/secrets` 返回名称、版本、更新时间、创建者。
**没有**任何接口能取回明文——明文只在工具执行前一刻出现在内存里。

### 3.3 Agent 级绑定

`agents.secret_names` 是允许使用的名称列表，和 `skill_names` 同一套规矩：
写入时校验名称必须存在（422），运行时按名称解析。

**Secret 不进版本快照**：回滚不该把凭据授权带回旧状态。
少授权是故障（工具报错），多授权是越权（工具能拿到不该拿的凭据）——
两者不对称，所以宁可让回滚不处理它。

### 3.4 参数级替换，不是环境变量注入

工具参数里的 `{{secret:NAME}}` 在**执行前一刻**替换：

```text
模型生成参数： {"text": "Bearer {{secret:GITHUB_TOKEN}}"}
落库（invocation / approval / 审计）： 同上，模板
执行时：      {"text": "Bearer ghp_xxx"}
```

为什么不做容器环境变量注入：

- 要改执行器协议（Docker 与 Firecracker 两条路径都得传 env）；
- 环境变量会被子进程、崩溃转储、`/proc/<pid>/environ` 读到；
- 参数级替换作用域最小，也最容易审计。

替换点在 `tool_gateway._invoke` 的**策略放行与人工审批之后、执行之前**：

- 审批人看到的是「要调用哪个工具、用到哪些 secret」，不是明文；
- 落库的 `arguments` 仍是模板，明文不落库；
- 审批重放会重新解析，所以轮换之后重放拿到的是新值。

### 3.5 失败一律 `secret_forbidden`

名称不存在、未绑定、密文解不开，对外都是 `secret_forbidden`（403）：
区分这些情况等于把「租户里有哪些 secret」变成可探测信息。

`secret.use` 审计只记名称，不记值、不记长度。

## 4. 边界（不做什么）

- **不做明文读回**。丢了的凭据只能重新轮换，不能取回。
- **不做多密钥版本**。`key_version` 是轮换计数，不是多把密钥并存；
  换 `SECRETS_KEY` 需要重新写入所有 secret（文档明确写出来，而不是假装能透明迁移）。
- **不做 KMS / Vault 集成**。自托管场景先保证「不在库里明文」；
  托管 KMS 属于部署层选择。
- **不做环境变量注入**（理由见 §3.4）。
- **不做按工具隔离的 secret 作用域**。作用域是 Agent：同一 Agent 的所有工具共享绑定列表。
- **不随备份导出**。`/backup/export` 不含 secret 密文，也不含 Agent 的 `secret_names`：
  备份文件通常是明文 JSON，把密文放进去等于把「哪把钥匙配哪扇门」一起交出去。
  导入后需要重新绑定 secret。

## 5. 验证

`backend/tests/governance/test_secrets.py`（11 条）：

- 未配置 `SECRETS_KEY` 写入 503；
- 返回体与列表里都没有明文/密文；同名写入是轮换且 `key_version` 递增；
- 只有 admin 能写（viewer / developer 403）；跨租户不可见；
- Agent 绑定不存在的名称 422，绑定后 `AgentRead` 能看到名称；
- **占位符在工具执行时替换**：工具结果里是明文，`tool_invocations.arguments` 里是模板；
- 未绑定 / 已删除的 secret → `secret_forbidden`，且错误信息里不含明文；
- `secret.use` 审计存在、含名称、不含值。

## 6. 界面

- 侧栏「凭据」页（`frontend/src/features/secrets/SecretsPanel.tsx`）：列表只显示
  名称 / 版本 / 时间 / 创建者，新建弹窗是「名称 + 值」，值输入框是密码框且不回填；
- Agent 编辑器的「凭据绑定」多选框从 `/secrets` 取名称，保存时写 `secret_names`；
- 没有写权限（非 admin）时页面只读。

## 7. 部署

```bash
# 生成一把密钥（32 字节）
python -c "import base64,os; print(base64.b64encode(os.urandom(32)).decode())"

# backend/.env
SECRETS_KEY=<上面的输出>
```

换密钥的影响：已有密文全部解不开 → 工具调用会返回 `secret_forbidden`。
这不是 bug，是「密钥即数据」的必然结果；发布前请先轮换所有 secret。

## 8. KMS 信封加密（P2）

打开 `SECRETS_KMS_ENABLED=true` 后，新写入的 Secret 与渠道配置不再直接用
`SECRETS_KEY` 解正文：

- 每次写入随机生成 32 字节 DEK，正文用 DEK 加密（AAD 仍绑定租户/名称）；
- DEK 由 `SECRETS_KMS_KEYS` 里对应版本的 KEK 包住，密文格式
  `env:<版本>:<wrapped_dek>:<nonce>:<cipher>`；
- 解密按密文里的版本选 KEK，所以轮换时保留旧版本即可双读；
- 旧格式 `nonce.cipher` 仍由 `SECRETS_KEY` 解密，迁移期两种密文并存。

```bash
# 生成两把 KEK（轮换期）
python -c "import base64,os; print(base64.b64encode(os.urandom(32)).decode())"

# backend/.env
SECRETS_KMS_ENABLED=true
SECRETS_KMS_KEYS={"1":"<旧 KEK>","2":"<新 KEK>"}
SECRETS_KMS_ACTIVE_VERSION=2
```

接云 KMS/HSM 时实现 `services/governance/keyring.py` 的 `KeyProvider` 协议
（`wrap` / `unwrap`）即可，`secrets.py` 和渠道配置不需要改。当前只提供
`LocalKeyProvider`；真实 KMS 的凭据、网络与审计待接入。
