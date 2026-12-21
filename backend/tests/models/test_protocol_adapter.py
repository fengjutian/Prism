from app.services.model_providers.protocol_adapter import ModelProtocolAdapter, ProtocolCapabilities


def _tool(name: str) -> dict:
    return {
        "type": "function",
        "function": {"name": name, "description": name, "parameters": {"type": "object"}},
    }


def test_invalid_tool_names_are_mapped_without_mutating_canonical_input():
    messages = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "call_1", "type": "function", "function": {"name": "browser.click", "arguments": "{}"}}
            ],
        }
    ]
    tools = [_tool("browser.click")]

    adapted = ModelProtocolAdapter().adapt(messages=messages, tools=tools)
    wire_name = adapted.tools[0]["function"]["name"]

    assert wire_name == "browser_click"
    assert wire_name.replace("_", "").isalnum()
    assert adapted.messages[0]["tool_calls"][0]["function"]["name"] == wire_name
    assert adapted.restore_tool_name(wire_name) == "browser.click"
    assert tools[0]["function"]["name"] == "browser.click"
    assert messages[0]["tool_calls"][0]["function"]["name"] == "browser.click"


def test_valid_names_pass_through_and_generated_aliases_do_not_shadow_them():
    adapter = ModelProtocolAdapter()
    first = adapter.adapt(messages=[], tools=[_tool("echo"), _tool("local_directory.read")])
    generated = first.tools[1]["function"]["name"]

    adapted = adapter.adapt(
        messages=[],
        tools=[_tool("echo"), _tool("local_directory.read"), _tool(generated)],
    )
    wire_names = [tool["function"]["name"] for tool in adapted.tools]

    assert wire_names[0] == "echo"
    assert wire_names[2] == generated
    assert len(set(wire_names)) == 3
    assert adapted.restore_tool_name(wire_names[1]) == "local_directory.read"


def test_overlong_tool_names_receive_bounded_aliases():
    canonical = "x" * 129
    adapted = ModelProtocolAdapter().adapt(messages=[], tools=[_tool(canonical)])
    wire_name = adapted.tools[0]["function"]["name"]

    assert len(wire_name) <= 128
    assert adapted.restore_tool_name(wire_name) == canonical


def test_common_tool_aliases_are_readable_and_reversible():
    names = ["artifact.read", "local_directory.list", "local_directory.read", "echo"]
    adapted = ModelProtocolAdapter().adapt(messages=[], tools=[_tool(name) for name in names])
    aliases = [tool["function"]["name"] for tool in adapted.tools]
    assert aliases == ["artifact_read", "local_directory_list", "local_directory_read", "echo"]
    assert [adapted.restore_tool_name(alias) for alias in aliases] == names


def test_alias_collisions_are_order_independent_and_respect_provider_limit():
    adapter = ModelProtocolAdapter(ProtocolCapabilities(max_tool_name_length=16))
    names = ["file.read", "file/read", "file_read", "local_directory.list", "目录"]
    first = adapter.adapt(messages=[], tools=[_tool(name) for name in names])
    second = adapter.adapt(messages=[], tools=[_tool(name) for name in reversed(names)])
    assert first.upstream_to_canonical == second.upstream_to_canonical
    assert first.restore_tool_name("file_read") == "file_read"
    assert set(first.upstream_to_canonical.values()) == set(names)
    assert all(0 < len(alias) <= 16 and alias.isascii() for alias in first.upstream_to_canonical)
