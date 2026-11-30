"""用 headless Chromium 真实走一遍前端。

覆盖：API Key 准入 → 建 Agent（window.prompt）→ 建会话 → 流式发消息 →
十一个视图 → 技能建/绑/删 → 窄屏与手机宽度布局，并保存截图。
"""

import sys
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

BASE = "http://localhost:5173"
API_KEY = "oak_e2e_admin_key_0001"


def launch(p):
    """优先用系统已安装的浏览器，避免下载 Chromium。"""
    for channel in ("msedge", "chrome"):
        try:
            return p.chromium.launch(channel=channel)
        except Exception as exc:  # noqa: BLE001 - 逐个降级
            print(f"[warn] 无法使用 {channel}: {exc}")
    print("[warn] 回退到 Playwright 自带 Chromium")
    return p.chromium.launch()


def main() -> int:
    shots = Path(sys.argv[1])
    shots.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = launch(p)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.goto(BASE, wait_until="networkidle")

        # ---- 1. 准入界面 ----
        assert page.locator(".key-input").count() == 1, "应要求输入 API Key"
        page.screenshot(path=str(shots / "00-gate.png"))
        page.fill(".key-input", API_KEY)
        page.click("button:has-text('进入')")
        page.wait_for_selector(".sidebar", timeout=10000)
        print("[ok] API Key 准入")

        # ---- 2. 新建 Agent（走 window.prompt）----
        page.once("dialog", lambda dialog: dialog.accept("demo-agent"))
        page.click(".label button")
        page.wait_for_selector(".agent", timeout=10000)
        print("[ok] 新建 Agent:", page.inner_text(".agent strong"))

        # ---- 3. 新建会话 ----
        page.click("button:has-text('新建会话')")
        page.wait_for_selector(".chat-head", timeout=10000)
        print("[ok] 新建会话:", page.inner_text(".chat-head b"))

        # ---- 4. 流式发消息 ----
        page.fill(".composer textarea", "你好，做个自我介绍")
        page.press(".composer textarea", "Enter")

        # 等到流结束：发送按钮回到「发送 ↑」且已有助手消息
        page.wait_for_function(
            """() => {
                const button = document.querySelector('.composer button.primary');
                const answer = document.querySelector('.message.assistant p');
                return button && button.textContent.includes('发送')
                    && answer && answer.textContent.length > 5;
            }""",
            timeout=20000,
        )
        answer = page.inner_text(".message.assistant p")
        print("[ok] 流式回答:", answer[:28].replace("\n", " "))
        page.screenshot(path=str(shots / "01-chat.png"))

        # ---- 4b. 会话模式切换 ----
        page.click(".mode-switch button:has-text('plan')")
        page.wait_for_timeout(400)
        active = page.inner_text(".mode-switch button.active")
        assert active.lower() == "plan", f"模式未切换: {active}"
        print("[ok] 会话模式切换到:", active)
        page.screenshot(path=str(shots / "01b-plan-mode.png"))

        # ---- 5. 四个视图 ----
        for label, name in [("工具", "02-tools"), ("运行", "03-runs"), ("组织", "04-org")]:
            page.click(f".nav button:has-text('{label}')")
            page.wait_for_timeout(800)
            page.screenshot(path=str(shots / f"{name}.png"))
            print(f"[ok] 视图 {label}: 标题 =", page.inner_text("header h1"))

        # ---- 6. 定时任务 ----
        page.click(".nav button:has-text('定时')")
        page.wait_for_timeout(500)
        page.fill(".stack input >> nth=1", "0 9 * * *")
        page.click("button:has-text('创建任务')")
        page.wait_for_selector("table.table tbody tr", timeout=10000)
        rows = page.locator("table.table tbody tr").count()
        print("[ok] 创建定时任务，列表行数:", rows)
        page.screenshot(path=str(shots / "08-cron.png"))
        assert page.inner_text("table.table tbody tr >> nth=0").find("0 9 * * *") >= 0

        # ---- 7. HITL：需要审批的工具 ----
        api = httpx.Client(
            base_url="http://127.0.0.1:8000/api/v1",
            headers={"Authorization": f"Bearer {API_KEY}"},
            trust_env=False,
            timeout=20,
        )
        agent_id = api.get("/agents").json()["items"][0]["id"]
        api.post(
            "/tools",
            json={
                "name": "echo",
                "description": "需要人工审批的回显",
                "input_schema": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                    "additionalProperties": False,
                },
                "requires_approval": True,
            },
        )
        api.post(
            "/policy-rules",
            json={"agent_id": agent_id, "tool_name": "echo", "effect": "allow"},
        )

        page.click(".nav button:has-text('对话')")
        page.wait_for_timeout(300)
        page.fill(".composer textarea", 'CALL:echo {"text":"hi"}')
        page.press(".composer textarea", "Enter")
        page.wait_for_selector(".approval-card", timeout=25000)
        print("[ok] 运行已暂停，出现待审批卡片")
        page.screenshot(path=str(shots / "09-approval.png"))

        page.click("button:has-text('批准并执行')")
        page.wait_for_timeout(2000)
        remaining = page.locator(".approval-card").count()
        print("[ok] 批准后剩余待审批:", remaining)
        assert remaining == 0

        # ---- 8. 长期记忆 ----
        page.click(".nav button:has-text('记忆')")
        page.wait_for_timeout(600)
        page.fill(".sessions textarea", "项目统一使用深色主题")
        page.click("button:has-text('保存记忆')")
        page.wait_for_timeout(900)
        rows = page.locator("table.table tbody tr").count()
        print("[ok] 记忆条数:", rows)
        assert rows >= 1
        page.screenshot(path=str(shots / "10-memory.png"))

        # ---- 8b. 知识库：建库 → 导入文档 → 检索 ----
        page.click(".nav button:has-text('知识库')")
        page.wait_for_timeout(600)
        page.fill(".sessions .stack input >> nth=0", "运维手册")
        page.click("button:has-text('创建知识库')")
        page.wait_for_selector(".base-pick", timeout=10000)
        page.click(".base-pick >> nth=0")
        page.wait_for_timeout(500)

        page.fill(".panel-body .stack input >> nth=0", "预算手册")
        page.fill(
            ".panel-body .stack textarea",
            "预算管理的第一条原则是先冻结非必要支出。任何超过五万元的采购都需要财务复核。",
        )
        page.click("button:has-text('导入文档')")
        page.wait_for_selector(".panel-body table.table tbody tr", timeout=10000)
        print("[ok] 知识库文档数:", page.locator(".panel-body table.table tbody tr").count())

        # 上传文件导入（解析 .txt）
        upload_file = shots / "upload.txt"
        upload_file.write_text("灾备机房在深圳，所有线上变更必须走灰度发布。", encoding="utf-8")
        page.set_input_files(".upload-box input[type=file]", str(upload_file))
        page.wait_for_timeout(1500)
        print("[ok] 上传后文档数:", page.locator(".panel-body table.table tbody tr").count())
        assert page.locator(".panel-body table.table tbody tr").count() >= 2

        page.fill(".panel-body .inline-form input", "预算超支了怎么办")
        page.click(".panel-body button:has-text('搜索')")
        page.wait_for_selector(".panel-body .feed li", timeout=10000)
        hit = page.inner_text(".panel-body .feed li")
        print("[ok] 检索命中:", hit.replace("\n", " ")[:40])
        assert "预算" in hit, f"检索结果应包含「预算」：{hit}"
        page.screenshot(path=str(shots / "11-knowledge.png"))

        # ---- 8c. 用量报表 ----
        page.click(".nav button:has-text('用量')")
        page.wait_for_timeout(800)
        assert page.locator(".stat").count() >= 1, "用量面板应显示指标卡"
        print("[ok] 用量指标:", page.inner_text(".stat-grid").replace("\n", " "))
        page.screenshot(path=str(shots / "12-usage.png"))

        # ---- 8d. 产物中心 ----
        page.click(".nav button:has-text('产物')")
        page.wait_for_timeout(800)
        assert page.inner_text("header h1").strip() == "产物", "应切到产物视图"
        # 列表接口必须调通：不能冒出错误提示
        assert page.locator(".error").count() == 0, page.inner_text(".error span")
        body_text = page.inner_text(".panel-body")
        # 本机没有 Docker，产物列表为空是正常的：面板要能正常渲染（表头或空态）
        assert ("产物 ID" in body_text) or ("还没有产物" in body_text), body_text[:80]
        print("[ok] 产物视图:", body_text.replace("\n", " ")[:40])
        page.screenshot(path=str(shots / "13-artifacts.png"))

        # ---- 8e. Agent 管理：改配置 → 自动存版 → 回滚 ----
        page.click(".nav button:has-text('Agent')")
        page.wait_for_timeout(600)
        assert page.locator("#agent-name").count() == 1, "应渲染 Agent 编辑表单"
        original_prompt = page.input_value("#agent-prompt")

        page.fill("#agent-prompt", "E2E 改过的提示词")
        page.click("button:has-text('保存')")
        page.wait_for_timeout(1000)
        version_count = page.locator(".sessions .feed li").count()
        print("[ok] Agent 版本数:", version_count)
        assert version_count >= 2, "保存后应自动多出一版"
        latest = page.inner_text(".sessions .feed li >> nth=0")
        assert "当前" in latest, f"最新一版应标为「当前」：{latest}"
        page.screenshot(path=str(shots / "14-agent-versions.png"))

        # 回滚到最早的那一版（列表按版本号降序，最后一条就是 v1）
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator(".sessions .feed li").last.locator("button:has-text('恢复')").click()
        page.wait_for_timeout(1000)
        restored = page.input_value("#agent-prompt")
        print("[ok] 回滚后的提示词:", restored[:30].replace("\n", " "))
        assert "E2E 改过的提示词" not in restored, "回滚应把提示词改回旧值"
        assert restored == original_prompt, "回滚后的提示词应与最初一致"
        page.screenshot(path=str(shots / "15-agent-rollback.png"))

        # ---- 8f. 审计视图：链校验 + 筛选 ----
        page.click(".nav button:has-text('审计')")
        page.wait_for_timeout(900)
        assert "链完整" in page.inner_text(".sessions"), "链校验结果应显示出来"
        rows = page.locator(".panel-body table.table tbody tr").count()
        assert rows >= 1, "审计表应有记录"
        print("[ok] 审计视图:", page.inner_text(".sessions").split("\n")[1])
        page.screenshot(path=str(shots / "16-audit.png"))

        # 按动作前缀筛：筛完只剩 tool.* 的动作。
        # 不断言"表里有某条具体记录"——e2e 库是累积的，具体记录可能在第二页。
        page.fill("#audit-action", "tool.")
        page.click("button:has-text('查询')")
        page.wait_for_timeout(800)
        actions = page.locator(".panel-body table.table tbody tr td:nth-child(2)").all_inner_texts()
        assert actions, "筛选后应有记录"
        assert all(item.startswith("tool.") for item in actions), actions[:5]
        print("[ok] 审计前缀筛选:", len(actions), "条都是 tool.*")
        page.screenshot(path=str(shots / "17-audit-filtered.png"))

        # ---- 8g. 技能管理：建 → 绑到 Agent → 引用挡住删除 → 解绑 → 删 ----
        # 名字带时间戳：e2e 库是累积的，固定名字第二次跑就会撞 409。
        stamp = int(time.time())
        skill_name = f"e2e_skill_{stamp}"
        agent_name = f"e2e_skill_agent_{stamp}"

        # 用界面的 ＋ 建 Agent：页面的 Agent 列表是登录时取的那一份，
        # 事后用 API 建的 Agent 不在里面，下面的 select 会找不到。
        page.once("dialog", lambda dialog: dialog.accept(agent_name))
        page.click(".label button")
        page.wait_for_timeout(1500)
        agent_id = next(
            item["id"]
            for item in api.get("/agents?limit=200").json()["items"]
            if item["name"] == agent_name
        )

        page.click(".nav button:has-text('技能')")
        page.wait_for_timeout(600)
        page.click(".sessions button:has-text('新建技能')")
        page.wait_for_selector("#skill-name", timeout=10000)
        page.fill("#skill-name", skill_name)
        page.fill("#skill-desc", "E2E 用的技能")
        page.fill("#skill-instructions", "回答时先打个招呼。")
        page.click(".panel-body button:has-text('创建')")
        # 必须等**这个**技能出现在列表里：e2e 库是累积的，
        # 只等 ".base-pick" 会命中上一轮遗留的旧条目，读到过期的列表。
        page.wait_for_selector(f".sessions .base-pick:has-text('{skill_name}')", timeout=10000)
        skill_names = page.locator(".sessions .base-pick b").all_inner_texts()
        print("[ok] 技能列表:", skill_names)
        assert skill_name in skill_names, skill_names
        page.screenshot(path=str(shots / "18-skills.png"))

        # 到 Agent 视图，勾上这个技能并保存
        page.click(".nav button:has-text('Agent')")
        page.wait_for_timeout(800)
        page.select_option(".sessions select", agent_id)
        page.wait_for_timeout(600)
        picker = page.locator("#agent-skills")
        assert picker.count() == 1, "Agent 侧应有技能选择器"
        picker.locator(f"label:has-text('{skill_name}') input").check()
        page.screenshot(path=str(shots / "18b-agent-skill-picker.png"))
        page.click("button:has-text('保存')")
        page.wait_for_timeout(1200)

        # 回到技能面板：应看见引用者，且删除按钮被禁用
        page.click(".nav button:has-text('技能')")
        page.wait_for_timeout(800)
        page.click(f".sessions .base-pick:has-text('{skill_name}')")
        page.wait_for_timeout(800)
        refs = page.locator(".panel-body .feed li").all_inner_texts()
        print("[ok] 引用者:", refs)
        assert any(agent_name in item for item in refs), refs
        assert page.locator(".panel-body button:has-text('删除')").is_disabled(), (
            "还有引用时删除按钮应禁用"
        )
        page.screenshot(path=str(shots / "19-skill-referenced.png"))

        # 解绑后再删：先在 Agent 里取消勾选并保存
        page.click(".nav button:has-text('Agent')")
        page.wait_for_timeout(800)
        page.select_option(".sessions select", agent_id)
        page.wait_for_timeout(600)
        page.locator(f"#agent-skills label:has-text('{skill_name}') input").uncheck()
        page.click("button:has-text('保存')")
        page.wait_for_timeout(1200)

        page.click(".nav button:has-text('技能')")
        page.wait_for_timeout(800)
        page.click(f".sessions .base-pick:has-text('{skill_name}')")
        page.wait_for_timeout(800)
        assert not page.locator(".panel-body button:has-text('删除')").is_disabled(), (
            "没有引用后删除按钮应可用"
        )
        page.once("dialog", lambda dialog: dialog.accept())
        page.click(".panel-body button:has-text('删除')")
        # 等它从列表里消失（列表是异步刷新的，不能立刻读）
        page.wait_for_function(
            """(name) => {
                const items = [...document.querySelectorAll('.sessions .base-pick b')];
                return !items.some(el => (el.textContent || '').includes(name));
            }""",
            arg=skill_name,
            timeout=10000,
        )
        skill_names = page.locator(".sessions .base-pick b").all_inner_texts()
        print("[ok] 删除后的技能列表:", skill_names)
        assert skill_name not in skill_names, skill_names
        page.screenshot(path=str(shots / "20-skill-deleted.png"))

        # ---- 8h. 斜杠命令：菜单 / /help / /status / /mode ----
        page.click(".nav button:has-text('对话')")
        page.wait_for_timeout(600)
        # 上一段建了新 Agent，切换 Agent 会清掉当前会话——没有会话就没有输入框
        if page.locator(".composer textarea").count() == 0:
            page.click("button:has-text('新建会话')")
            page.wait_for_selector(".composer textarea", timeout=10000)

        # 输入 "/" 弹出命令菜单
        page.fill(".composer textarea", "/")
        page.wait_for_selector(".slash-menu", timeout=5000)
        menu_count = page.locator(".slash-item").count()
        print("[ok] 斜杠菜单项数:", menu_count)
        assert menu_count >= 5, menu_count
        page.screenshot(path=str(shots / "21-slash-menu.png"))

        # 从菜单里选 /help，再回车执行
        page.click(".slash-item:has-text('/help')")
        assert page.input_value(".composer textarea").startswith("/help")
        page.press(".composer textarea", "Enter")
        page.wait_for_selector(".command-note", timeout=5000)
        help_text = page.inner_text(".command-note pre")
        print("[ok] /help 输出行数:", len(help_text.splitlines()))
        assert "/status" in help_text, help_text[:120]
        page.screenshot(path=str(shots / "22-slash-help.png"))

        # /status：服务端命令，返回会话概况
        page.fill(".composer textarea", "/status ")
        page.press(".composer textarea", "Enter")
        page.wait_for_timeout(1500)
        assert page.locator(".command-note").count() >= 2, "应有两条命令结果"
        status_text = page.locator(".command-note pre").last.inner_text()
        print("[ok] /status 输出:", status_text.replace("\n", " ")[:60])
        assert "会话" in status_text, status_text[:120]
        page.screenshot(path=str(shots / "23-slash-status.png"))

        # /mode plan：切会话模式
        page.fill(".composer textarea", "/mode plan")
        page.press(".composer textarea", "Enter")
        page.wait_for_timeout(1500)
        active = page.inner_text(".mode-switch button.active")
        print("[ok] /mode 切到的模式:", active)
        assert active.lower() == "plan", active

        # ---- 9. 窄屏 / 手机宽度 ----
        page.click(".nav button:has-text('对话')")
        page.set_viewport_size({"width": 900, "height": 820})
        page.wait_for_timeout(500)
        page.screenshot(path=str(shots / "05-narrow-900.png"))
        sidebar = page.locator(".sidebar").bounding_box()
        print("[ok] 900px 下侧栏宽度:", round(sidebar["width"]))
        assert sidebar["width"] > 800, "窄屏时侧栏应变成整宽顶栏"

        page.set_viewport_size({"width": 420, "height": 820})
        page.wait_for_timeout(500)
        page.screenshot(path=str(shots / "06-mobile-420.png"))
        sidebar = page.locator(".sidebar").bounding_box()
        print("[ok] 420px 下侧栏宽度:", round(sidebar["width"]))
        assert sidebar["width"] > 380, "手机宽度下侧栏应仍为整宽"

        # 页面不应出现横向滚动（表格改用自身滚动）
        overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
        print("[ok] 横向溢出像素:", overflow)
        assert overflow <= 1, "手机宽度下不应出现整页横向滚动"

        # ---- 7. 错误提示 ----
        page.set_viewport_size({"width": 1280, "height": 900})
        page.click(".nav button:has-text('工具')")
        page.wait_for_timeout(400)
        # 故意用一个非法 schema 触发后端 422
        page.fill(".stack input >> nth=0", "bad-tool")
        page.fill(".stack textarea", "{not json}")
        page.click("button:has-text('注册工具')")
        page.wait_for_selector(".error", timeout=5000)
        print("[ok] 错误提示:", page.inner_text(".error span")[:40])
        page.screenshot(path=str(shots / "07-error.png"))

        browser.close()

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
