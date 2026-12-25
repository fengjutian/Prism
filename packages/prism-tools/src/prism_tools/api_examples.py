TOOLS = {
    "api.mock_start": ("从 OpenAPI 或响应示例启动本机 Mock 服务", "path", False),
    "api.mock_status": ("查看当前 Agent 的 Mock 服务状态与剩余时间", "", True),
    "api.mock_stop": ("停止指定本机 Mock 服务并释放端口", "service_id", False),
    "api.mock_history": ("查看近期请求方法、匹配模板和状态，不记录正文", "service_id", True),
    "api.mock_routes": ("预览可用模拟路由和状态码", "path", True),
    "api.request": ("向本 Agent 的 Mock 服务发送 HTTP 请求并读取 JSON", "service_id method route", True),
    "api.assert_response": (
        "检查模拟响应状态及指定 JSON Pointer 的值",
        "service_id method route expected_status pointer expected",
        True,
    ),
    "api.test_suite": ("批量执行本地接口测试并汇总断言结果", "service_id cases", True),
    "api.test_report": ("根据本地示例和用例生成独立 HTTP 测试报告", "path cases", False),
    "api.example_gaps": ("列出 OpenAPI 缺失 JSON 示例的响应", "path", True),
    "api.example_check": ("按 OpenAPI 响应模型校验内嵌 JSON 示例", "path", True),
    "api.test_template": ("从 OpenAPI 或示例生成可编辑的测试用例文件", "path", False),
}
