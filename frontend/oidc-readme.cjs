const fs=require("fs");
const p="D:/github/open-agent-os/README.md";
let t=fs.readFileSync(p,"utf8");
const oldLine="把它填到 `backend/.env` 的 `BOOTSTRAP_ADMIN_API_KEY`（或直接贴到前端界面），之后所有请求都要带凭据：";
const newLine="把它填到 `backend/.env` 的 `BOOTSTRAP_ADMIN_API_KEY`，用于 curl / CI / 运维脚本；网页登录不再输入 API Key，改用 OIDC 单点登录（见下文）。之后所有 API 请求都要带凭据：";
if(!t.includes(oldLine)) throw new Error("auth paragraph anchor missing");
t=t.replace(oldLine,newLine);

const oidcAnchor="## OIDC / JWT 认证（可选）\r\n\r\n除了 API Key，还可以直接接企业 IdP。三项配齐即启用：";
const oidcNew=`## OIDC / JWT 认证（可选）

除了 API Key，还可以直接接企业 IdP。三项配齐即启用：`;
if(!t.includes(oidcAnchor)) throw new Error("oidc anchor missing");
t=t.replace(oidcAnchor,oidcNew);

const insertAfter="```\n\n- **与 API Key 并存**：凭据带两个点就按 JWT 处理，否则按 API Key 查库";
// 前端登录说明插在 curl 示例之后、并存说明之前
const frontendNote=`

### 前端登录

网页端已移除 API Key 输入框，登录页走 OIDC **Authorization Code + PKCE**：

- 在 \`frontend/.env\` 配 \`VITE_OIDC_ISSUER\`、\`VITE_OIDC_CLIENT_ID\`、\`VITE_OIDC_SCOPE\`；
  需要指定受众时再加 \`VITE_OIDC_AUDIENCE\`，示例见 \`frontend/.env.example\`。
- 在 IdP 里登记回调地址 \`<前端站点>/auth/callback\`。
- 后端仍用 \`OIDC_ISSUER\` / \`OIDC_AUDIENCE\` / \`OIDC_JWKS_URL\` 校验前端拿到的 access token。
- token 存在 \`sessionStorage\`，关闭标签页即失效；收到 401 会清除并回到登录页。
`;
if(!t.includes(insertAfter)) throw new Error("oidc body anchor missing");
t=t.replace(insertAfter,insertAfter+frontendNote);
fs.writeFileSync(p,t,"utf8");
console.log("readme auth updated");
