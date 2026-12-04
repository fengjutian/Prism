# 版本信息与更新可用性检查

> 对标对象：Octop 的「自更新」（本仓功能清单里长期是 🟡「自更新未做」——
> 见 `docs/features/planning/octop-feature-inventory.md`）
> 状态：**已实现**（后端：`GET /api/v1/version` + `GET /api/v1/version/update`，
> 更新检查默认关 `UPDATE_CHECK_ENABLED=false`；前端：❌ 未做，见 §4「明确不做」）
> 目标版本：缺口补齐 W4（设计稿见 [gap-closing-plan.md](../planning/gap-closing-plan.md) §5.3）

## 1. 问题

仓库里**没有版本号的定义**：grep `__version__|VERSION` 在 `backend/app` 零命中，
根目录没有 `VERSION` 文件，文档里也没有一处说「现在跑的是哪一版」。

运维要确认「线上跑的那个 commit 是不是我以为的那个」时，只能进容器里
`docker exec` 翻文件；用户问「这个平台是哪个版本」时，界面答不上来。

## 2. 根因

**不是「忘了加一个常量」，而是「自更新」这个需求本身在本仓不成立。**

安装形态是 docker（`backend/Dockerfile` + `docker-compose.yml`）与本地源码
（`scripts/dev.py`）。容器化部署的更新方式是**拉新镜像**，
不是让进程替换自己的二进制——容器里就算把二进制换了，下次重建镜像照样回到旧版；
而且容器多半是**只读根文件系统**，`replacing myself` 这套在生产里根本跑不通。

所以本仓的「自更新」被重新定义为它**有用**的那一半：

1. **版本信息**——现在跑的是哪个版本、哪个 commit、什么时候构建的；
2. **更新可用性检查**——有没有新版本可拉（**只读**，绝不下载、绝不替换）。

「怎么升级」始终是运维的事：docker 拉新镜像，源码形态 `git pull`。

## 3. 方案

### 3.1 版本来源（`backend/app/core/version.py`）

优先级从高到低：

1. **构建期注入**：`APP_VERSION` / `APP_COMMIT` / `APP_BUILD_TIME`
   （镜像形态走这条，值在构建时定死，运行期不可改）；
2. **git**（源码形态）：commit 取 `git rev-parse HEAD`，找不到就 `"unknown"`；
3. 都没有 → `commit="unknown"`、`source="default"`。

**取不到不是错误**：镜像里没有 `.git` 是常态，没装 git 也是常态，
这时接口照常 200，只是 `commit` 是 `"unknown"`。

### 3.2 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/version` | `version` / `commit` / `build_time` / `api_version` / `source` / `ws_enabled` |
| GET | `/api/v1/version/update` | `checked` / `update_available` / `current_version` / `latest_version` / `message` |

`ws_enabled` 是**部署属性**（WebSocket 网关开没开）：前端据此决定聊天走 WS
还是 SSE——SSE 始终是主通道，WS 只是可选通道（见 [ws-gateway.md](../integrations/ws-gateway.md)）。

两个端点都在 `/api/v1` 下，因此**需要鉴权**——
版本号与 commit 属于部署信息，不该匿名可读
（`backend/tests/identity/test_auth.py` 的结构性防呆会把没鉴权的 `/api/v1` 路由判为红）。

### 3.3 更新检查的三种结果

`update_available` 是**三态**而不是布尔：

- `checked=false, update_available=null`：**没查成**
  （未启用 / 没配地址 / 外网不通 / 发布源没给版本号）；
- `checked=true, update_available=true`：有更新；
- `checked=true, update_available=false`：已是最新。

「没查成」与「查了确实没有更新」是两回事，混成一个布尔就会在断网时
骗运维说「你已经是最新版了」。

失败一律降级成「无法检查」而不是报错——更新检查失败不该影响平台。

### 3.4 限流

更新检查会发外部请求，结果按**小时**缓存
（`backend/app/core/version.py` 的 `_UPDATE_CACHE_TTL_SECONDS = 3600`），
不该每次打开「关于」面板都打一次外网。

检查本身**默认关闭**（`UPDATE_CHECK_ENABLED=false`），
默认地址指向本仓的 GitHub Releases `latest` 接口，但没开关就不会发请求。

## 4. 边界

- **只读**：这两个端点不做任何写操作，不下载、不替换、不落库；
- **默认不外联**：更新检查默认关，关着时**一次外部请求都不发**；
- **失败降级**：外网不通、源返回怪形状、超时——都只影响 `message`，
  平台照常工作；
- **版本号比较是启发式的**：两边都能解析成数字段时按段比较
  （`1.10.0 > 1.9.0`）；解析不了就退化成「不相等即认为有更新」——
  这时宁可多提示一次，也不该把真有更新说成没有；
- **需要鉴权**：未登录读不到版本信息。

## 5. 明确不做

- **不做「下载并替换二进制」**：docker 形态下不成立，见 §2；
- **不做前端「关于」面板**：本轮只交后端接口；
  面板属于「版本信息 + 更新提示」的展示层，等前端排期；
- **不做多渠道发布源**：只支持一个 JSON 地址（GitHub Releases 或
  `{"version": ...}` / `{"tag_name": ...}` 形状），不做聚合、不做优先级列表；
- **不做数据库里的版本台账**：版本是**部署**的属性，不是**租户**的属性，
  落库反而会引入「哪个租户看到哪个版本」的伪问题；
- **不做 git 拉取**：`git pull` 是源码形态运维自己的事，平台不碰工作树。
