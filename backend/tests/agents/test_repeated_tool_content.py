from app.services.agents.runtime.run_context import repeated_tool_content


def test_count_only_extra_exact_tool_text_without_payloads():
    messages = [
        {"role": "assistant", "content": "敏感"},
        {"role": "tool", "content": ["敏感"]},
        {"role": "tool", "content": None},
        *[{"role": "tool", "content": " "} for _ in range(2)],
        *[{"role": "tool", "content": "敏感"} for _ in range(3)],
        {"role": "tool", "content": "敏感 "},
    ]
    assert repeated_tool_content(messages) == {"count": 2, "chars": 4}
    assert repeated_tool_content(messages[-2:]) == {"count": 0, "chars": 0}
