# 个人资料与个人头像

**状态**：✅ 已实现（后端 + 前端）
**入口**：右上角账号菜单 →「个人资料」，路由 `/profile`

## 1. 为什么要有这一页

在此之前，「我是谁」这件事只在 API 层可见：`users` 表有 `display_name` / `email`，
但界面没有任何地方能改，头像也只有 Agent 有。结果是：

- 管理员改名只能进数据库；
- 头像永远是按名字生成的 DiceBear 图，成员列表里一堆「AD」「AD」分不清；
- 用户看到「admin / ADMIN」却不知道这代表什么角色、用哪种方式登录。

## 2. 接口

全部挂在 `/api/v1/me` 下，**只作用于请求者自己**，没有 `user_id` 入参：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/me/profile` | 资料（名称、邮箱、角色、登录方式、头像 sha） |
| PATCH | `/me/profile` | 改显示名 / 邮箱；不传就不动，邮箱传空串表示清空 |
| GET | `/me/avatar` | 头像二进制（ETag = 内容 sha256，`private` 缓存） |
| PUT | `/me/avatar` | 上传/替换头像（multipart） |
| DELETE | `/me/avatar` | 恢复生成头像；没有头像时也返回 204（幂等） |

`PATCH` 返回改完的**完整**资料，调用方不必再读一次。

## 3. 关键设计

### 3.1 按「人」存，不按凭据存

资料落在 `users`（`Principal.user_id`），不是 `api_keys`。同一个人用两把密钥登录
必须看到同一份资料、同一张脸——这与偏好设置是同一条不变量。

### 3.2 viewer 也能改自己的

`/me/profile` 不要求管理员权限：它只影响本人，不触碰共享数据，不构成提权路径。
角色的**读**也在这里（只读展示），写角色仍然只走管理员接口。

### 3.3 头像复用 Agent 那一套

校验与存储完全复用 `services/agents/catalog/avatars.py`：魔数白名单（PNG / JPEG / WebP，
不收 SVG）、大小与边长上限、sha256 作 ETag 与缓存键。区别只有存储 key 前缀：

```
avatars/{tenant}/{agent_id}/{sha}.{ext}         # Agent
avatars/users/{tenant}/{user_id}/{sha}.{ext}    # 人
```

分开前缀是为了清理时能区分「删这个 Agent 的头像」与「删这个人的头像」。

### 3.4 前端：一个 store，两个消费者

`stores/profile.ts` 持有一份资料，标题栏的头像与资料页共用它，并用一个在途
promise 去重——同屏两个组件不会各拉一次。保存名称后顺带刷新 `useAuth().loadMe()`，
标题栏才会立刻变。

没有自定义头像时回退到**内置头像**：按显示名从 DiceBear `voxel-bot`（CC0）
的 36 个预设里确定性地挑一个，不再用首字母色块（同一批「AD」分不清，也容易
被当成占位符）。资料页的「内置头像」选择器与 Agent Studio 共用同一套预设，
覆盖机器人 / 小动物 / 卡通人物三组；点选后光栅化成 PNG，走与上传相同的
`PUT /me/avatar` 校验与存储路径。

## 4. 已知边界

- 头像上限 256 KB、边长 4096（`AVATAR_MAX_BYTES` / `AVATAR_MAX_DIMENSION`，服务端配置）；
- 改邮箱不做完整 RFC 校验（只判 `@` 与长度）：邮箱目前只用于邀请认领；
- 资料页不提供「改密码」：密码属于身份系统，走管理员/身份源。
