/** 浏览器端 OIDC 登录：Authorization Code + PKCE。
 *
 * 后端只做 JWT 校验（OIDC_ISSUER / OIDC_AUDIENCE / OIDC_JWKS_URL），
 * 所以前端直接从 IdP 拿 access token，再作为 Bearer 调本系统的 API。
 */

const PENDING_KEY = "agent_platform.oidc.pending";
const DISCOVERY_TTL = 5 * 60 * 1000;

export interface OidcConfig {
  issuer: string;
  clientId: string;
  scope: string;
  audience?: string;
  redirectUri: string;
}

interface Discovery {
  authorizationEndpoint: string;
  tokenEndpoint: string;
  endSessionEndpoint?: string;
}

interface PendingLogin {
  state: string;
  verifier: string;
  redirectUri: string;
  tokenEndpoint: string;
  returnTo: string;
  createdAt: number;
}

const env = import.meta.env;

function clean(value: string | undefined): string {
  return (value ?? "").trim();
}

export function getOidcConfig(): OidcConfig | null {
  const issuer = clean(env.VITE_OIDC_ISSUER).replace(/\/+$/, "");
  const clientId = clean(env.VITE_OIDC_CLIENT_ID);
  if (!issuer || !clientId) return null;
  return {
    issuer,
    clientId,
    scope: clean(env.VITE_OIDC_SCOPE) || "openid profile email",
    audience: clean(env.VITE_OIDC_AUDIENCE) || undefined,
    redirectUri: clean(env.VITE_OIDC_REDIRECT_URI)
      || `${window.location.origin}/auth/callback`,
  };
}

export function isOidcConfigured(): boolean {
  return getOidcConfig() !== null;
}

const discoveryCache = new Map<string, {at: number; value: Discovery}>();
const discoveryInflight = new Map<string, Promise<Discovery>>();

/** 从 issuer 的 well-known 文档里拿授权/令牌端点。 */
async function discover(config: OidcConfig): Promise<Discovery> {
  const cached = discoveryCache.get(config.issuer);
  if (cached && Date.now() - cached.at < DISCOVERY_TTL) return cached.value;
  const inflight = discoveryInflight.get(config.issuer);
  if (inflight) return inflight;

  const request = (async () => {
    const response = await fetch(
      `${config.issuer}/.well-known/openid-configuration`,
      {headers: {Accept: "application/json"}},
    );
    if (!response.ok) {
      throw new Error(`无法读取 OIDC 配置（HTTP ${response.status}）`);
    }
    const body = await response.json() as Record<string, unknown>;
    const authorizationEndpoint = String(body.authorization_endpoint ?? "");
    const tokenEndpoint = String(body.token_endpoint ?? "");
    if (!authorizationEndpoint || !tokenEndpoint) {
      throw new Error("OIDC 配置缺少 authorization_endpoint / token_endpoint");
    }
    const value: Discovery = {
      authorizationEndpoint,
      tokenEndpoint,
      endSessionEndpoint: body.end_session_endpoint
        ? String(body.end_session_endpoint) : undefined,
    };
    discoveryCache.set(config.issuer, {at: Date.now(), value});
    return value;
  })();

  discoveryInflight.set(config.issuer, request);
  try {
    return await request;
  } finally {
    discoveryInflight.delete(config.issuer);
  }
}

function base64url(bytes: Uint8Array): string {
  let text = "";
  for (const byte of bytes) text += String.fromCharCode(byte);
  return btoa(text).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function randomToken(size = 48): string {
  const bytes = new Uint8Array(size);
  crypto.getRandomValues(bytes);
  return base64url(bytes);
}

async function pkceChallenge(verifier: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return base64url(new Uint8Array(digest));
}

function readPending(): PendingLogin | null {
  const raw = sessionStorage.getItem(PENDING_KEY);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as PendingLogin;
    return parsed && typeof parsed.state === "string" ? parsed : null;
  } catch {
    return null;
  }
}

function safeReturnTo(value: string): string {
  if (!value.startsWith("/") || value.startsWith("//")) return "/chat";
  return value;
}

/** 跳转到 IdP 授权页。returnTo 默认回当前页面。 */
export async function startOidcLogin(returnTo?: string): Promise<void> {
  const config = getOidcConfig();
  if (!config) throw new Error("尚未配置 OIDC（缺少 VITE_OIDC_ISSUER / VITE_OIDC_CLIENT_ID）");
  const meta = await discover(config);
  const verifier = randomToken();
  const state = randomToken(24);
  const pending: PendingLogin = {
    state,
    verifier,
    redirectUri: config.redirectUri,
    tokenEndpoint: meta.tokenEndpoint,
    returnTo: safeReturnTo(returnTo ?? `${window.location.pathname}${window.location.search}`),
    createdAt: Date.now(),
  };
  sessionStorage.setItem(PENDING_KEY, JSON.stringify(pending));

  const url = new URL(meta.authorizationEndpoint);
  url.searchParams.set("response_type", "code");
  url.searchParams.set("client_id", config.clientId);
  url.searchParams.set("redirect_uri", config.redirectUri);
  url.searchParams.set("scope", config.scope);
  url.searchParams.set("state", state);
  url.searchParams.set("code_challenge", await pkceChallenge(verifier));
  url.searchParams.set("code_challenge_method", "S256");
  if (config.audience) url.searchParams.set("audience", config.audience);
  window.location.assign(url.toString());
}

export interface OidcLoginResult {
  accessToken: string;
  returnTo: string;
}

/** 处理 IdP 回调：校验 state、换 token。同一 code 重复调用会抛错。 */
export async function finishOidcLogin(params: URLSearchParams): Promise<OidcLoginResult> {
  const error = params.get("error");
  if (error) {
    throw new Error(params.get("error_description") || `OIDC 登录失败：${error}`);
  }
  const code = params.get("code");
  const state = params.get("state");
  if (!code || !state) throw new Error("OIDC 回调缺少 code / state");

  const pending = readPending();
  if (!pending) throw new Error("登录会话已丢失，请重新登录");
  if (pending.state !== state) throw new Error("OIDC state 校验失败，请重新登录");
  if (Date.now() - pending.createdAt > 10 * 60 * 1000) {
    sessionStorage.removeItem(PENDING_KEY);
    throw new Error("登录已超时，请重新登录");
  }

  const body = new URLSearchParams({
    grant_type: "authorization_code",
    code,
    redirect_uri: pending.redirectUri,
    client_id: getOidcConfig()?.clientId ?? "",
    code_verifier: pending.verifier,
  });
  const response = await fetch(pending.tokenEndpoint, {
    method: "POST",
    headers: {
      "Content-Type": "application/x-www-form-urlencoded",
      Accept: "application/json",
    },
    body,
  });
  const payload = await response.json().catch(() => ({})) as Record<string, unknown>;
  if (!response.ok || payload.error) {
    const message = String(payload.error_description ?? payload.error ?? `HTTP ${response.status}`);
    throw new Error(`换取 access token 失败：${message}`);
  }
  const accessToken = String(payload.access_token ?? "");
  if (!accessToken) throw new Error("OIDC 响应缺少 access_token");

  sessionStorage.removeItem(PENDING_KEY);
  return {accessToken, returnTo: pending.returnTo};
}

export function clearOidcPending(): void {
  sessionStorage.removeItem(PENDING_KEY);
}
