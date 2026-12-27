"""平台级全局表登记表：不属于任何租户，因此没有 `tenant_id`，也不继承 `TenantScoped`。

为什么需要这张登记表：

- 租户过滤靠 `with_loader_criteria(TenantScoped, ...)`，只作用于 `TenantScoped`
  的子类，所以全局表天然不会被过滤；
- 但结构性不变量测试要求「除隔离边界本身外，每个映射类都得有 `tenant_id`」，
  新增一张全局表必须在这里**显式登记**，否则门禁立刻变红。
  这是有意的「意图声明」，不是把检查关掉。

登记项以**表名**为准：表名是库里的稳定身份（改表名就要改迁移），
测试还会反查这些表名是否真的存在，防止留下悄悄生效的过期豁免。

当前登记：

- `tenants`：租户本身，就是隔离边界；
- `guardrail_policy_templates` / `guardrail_policy_template_versions`：
  平台级内容审核策略模板及其版本快照。写入只允许平台超管，
  租户侧的行为由租户级的 `guardrail_policy_template_overrides` 承载。
"""

PLATFORM_GLOBAL_TABLES: frozenset[str] = frozenset(
    {
        "tenants",
        "guardrail_policy_templates",
        "guardrail_policy_template_versions",
    }
)
