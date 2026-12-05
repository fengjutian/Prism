"""连接器（Connector）：目录、实例与 MCP 装配。

模块边界：

- ``catalog`` 读**随代码发布**的 JSON（内容跟版本走，不落库）；
- ``instances`` 管**落库**的连接实例（凭证加解密、作用域、解析）；
- ``sync`` 把某个实例的工具同步进 ``tool_definitions``。

设计见 docs/features/integrations/connectors.md。
"""
