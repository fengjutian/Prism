# L2 独立网关：服务凭据安全评审（P2）

<!-- acceptance: im-gateway-compose status: implemented_pending_env -->
验收状态：**真实 compose 双容器闭环未跑通**（[验收证据](../../acceptance/evidence/im-gateway-compose.md)）

> 状态：**已完成第一轮评审并修复 4 项**
> 范围：`prism-gateway serve` 与 backend 内部接口 ` /api/v1/internal/channels/*`
> 关联：[im-gateway-package.md](im-gateway-package.md)、[information-confidentiality.md](../governance/information-confidentiality.md)

## 1. 资产与信任边界

| 资产 | 位置 | 泄露后果 |
|---|---|---|
| 渠道凭据（AppSecret、EncodingAESKey、Token） | 内部 `GET /channels/{id}` 响应，解密后 | 可直接以企业身份发消息、读回调 |
| 服务凭据 `CHANNEL_GATEWAY_SERVICE_KEY` | 两侧环境变量 | 可冒充网关调用全部内部接口 |
| 入站消息 / Agent 回复 | `POST /messages` | 可读业务内容、消耗模型配额 |
| 渠道事件状态 | `POST /events/{id}` | 可篡改投递状态、审计 |

信任边界：平台公网回调 → 网关进程（内网）→ backend（内网）。网关进程持有
**渠道凭据明文**，backend 持有**服务凭据**；两者都只应存在于受控网络。

## 2. 威胁与结论

| # | 威胁 | 结论 | 处置 |
|---|---|---|---|
| T1 | 截获一份合法请求后改路径/方法重放 | 原实现只签 `timestamp+body`，**可横向移动** | ✅ 签名改为 `method + path + timestamp + body`，客户端/服务端同步 |
| T2 | 超大请求体在签名校验前耗内存/CPU | 原实现无上限 | ✅ `CHANNEL_GATEWAY_INTERNAL_MAX_BYTES`（默认 12 MiB，容纳 L2 图片 base64），超限 413 |
| T3 | 代理/浏览器缓存含凭据的配置响应 | 原实现无缓存头 | ✅ 内部接口统一 `Cache-Control: no-store` / `Pragma: no-cache` |
| T4 | 服务凭据轮换必须停机、旧请求立即失败 | 原实现只有单 key | ✅ 新增 `CHANNEL_GATEWAY_SERVICE_KEY_PREVIOUS`，新旧双读；网关只用当前 key |
| T5 | 60 秒内重放同一路径同一 body | 仍可能 | 接受：**不存重放缓存**。缓解靠短时间窗 + 内网 + 幂等事件约束（重复消息不会重发） |
| T6 | 服务凭据落在 compose/env/进程环境 | 仍存在 | 接受：只进环境变量，不落库、不打日志；生产用 K8s Secret / 受管密钥 |
| T7 | 内部接口随 backend 8000 端口暴露到宿主机 | 仍存在 | 接受：代码层只有 404/鉴权，真正的边界是网络 ACL；生产不要发布 8000 到公网 |
| T8 | 配置接口返回解密凭据，被网关进程内存 dump | 仍存在 | 接受：L2 的固有代价（文档 §9 风险 3）；不需要流量隔离就停在 L1 |
| T9 | 伪造/暴力服务签名 | 低 | HMAC-SHA256 + 常量时间比较；无速率限制（内网） |
| T10 | 错误信息泄露内部细节 | 低 | 401/404 不区分具体 key；网关日志只记 channel_id 与异常类型 |
| T11 | 跨租户读取渠道配置 | 低 | 渠道 id 是 UUID，服务凭据本身是受信主体；L1/L2 都只用 id 定位租户 |
| T12 | 时间戳篡改/过期 | 已覆盖 | ±60 秒，超出 401 |

## 3. 签名协议（现行）

```text
canonical = METHOD + "\n" + PATH + "\n" + TIMESTAMP + "\n" + BODY
X-Gateway-Signature = hex(HMAC-SHA256(SERVICE_KEY, canonical))
X-Gateway-Timestamp = Unix 秒
```

- `PATH` 用请求的原始路径（含 `/api/v1/internal/...`），网关与后端必须一致；
- 轮换期后端接受 `SERVICE_KEY` 或 `SERVICE_KEY_PREVIOUS`，网关只签名当前 key；
- 服务凭据为空 → 整组接口 404（默认不暴露）；
- 响应统一 `no-store`。

## 4. 部署检查清单

- [ ] `CHANNEL_GATEWAY_SERVICE_KEY` 随机生成（≥32 字节），只存在 Secret 中；
- [ ] 不把 backend 8000 / gateway 8090 发布到公网；只在 compose/K8s 内网互通；
- [ ] 轮换：先加 `..._PREVIOUS=旧 key`、`...=新 key` 重启两侧 → 观察 → 删除旧 key；
- [ ] 网关容器与 backend 不同宿主时，链路走 mTLS 或服务网格（当前 compose 同网络，未做 mTLS）；
- [ ] 检查访问日志不打印 `Authorization` / `X-Gateway-Signature` / 请求体；
- [ ] 确认 `/api/v1/internal/*` 不出现在 OpenAPI 与前端契约（当前是 `include_in_schema=False`）。

## 5. 已验证 / 未验证

**已由测试覆盖**

- 路径/方法绑定：旧口径签名 401；GET 签名重放到 POST 路径 401；
- 时间窗过期 401；错误 key 401；无 key 404；
- 轮换期旧 key 可用；
- 超过 body 上限 413；
- 配置响应 `Cache-Control: no-store`；
- 网关客户端签名固定向量（method/path/timestamp/body）。

**未验证 / 残留**

- 真实 K8s 网络策略、mTLS、服务网格；
- 60 秒内同路径重放（无 nonce 缓存）；
- 服务凭据轮换的线上演练；
- 网关进程被攻破后的凭据内存保护（L2 固有风险）。
