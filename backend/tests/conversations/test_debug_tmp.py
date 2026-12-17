from __future__ import annotations


def test_debug_todos(client, conversation):
    response = client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={
            "content": (
                'CALL:write_todos {"todos": '
                '[{"content": "探索原站", "status": "in_progress"}, '
                '{"content": "实现首页", "status": "pending"}]}'
            )
        },
    )
    print("POST", response.status_code, response.text[:3000])
    listing = client.get(f"/api/v1/conversations/{conversation['id']}/messages").json()
    print("LIST", listing)
