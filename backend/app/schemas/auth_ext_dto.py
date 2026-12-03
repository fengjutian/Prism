"""OAuth / LDAP 登录的请求与响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.dto import PasswordLoginResult


class AuthMethodsRead(BaseModel):
    password: bool
    oidc: bool
    oauth: bool
    ldap: bool


class OAuthStartRead(BaseModel):
    authorize_url: str
    redirect_uri: str


class OAuthCallbackRequest(BaseModel):
    code: str = Field(..., max_length=4000)
    state: str = Field(..., max_length=4000)


class OAuthLoginResult(PasswordLoginResult):
    # 登录成功后前端该去哪（来自签名 state，已校验过前缀）。
    next: str = "/chat"


class LdapLoginRequest(BaseModel):
    username: str = Field(..., max_length=200)
    password: str = Field(..., min_length=1, max_length=200)
