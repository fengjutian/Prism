"""One SQL classification for the registry and the agent's tool center."""

from sqlalchemy import case, or_

from app.models.entities import ToolDefinition

_PREFIXES = {
    "archives": ("workspace.export_zip", "archive7z.", "zip_aes.", "zip.", "tar.", "gzip.", "rar."),
    "media": ("image.", "audio.", "video.", "media.", "voice."),
    "data": ("data.", "database.", "csv.", "json.", "base64_", "chart_"),
    "office": ("office.", "pdf.", "excel.", "word.", "ppt.", "convert.", "ocr."),
    "drawing": ("diagram.", "visio."),
    "communication": ("mail.", "calendar."),
    "browser": ("browser.", "site."),
    "workspace": ("workspace.", "local_directory.", "file."),
    "artifacts": ("artifact.", "send_file_to_user"),
    "git": ("git.",),
    "knowledge": ("knowledge_", "memory_", "knowledge.", "memory.", "kb."),
    "agents": ("agent.", "agent_list", "spawn_subagent", "ask_user_question", "write_todos", "run.", "task."),
    "automation": ("cronjob.", "workflow."),
    "skills": ("skill.",),
    "web": ("web_", "http."),
    "execution": ("shell.", "code.", "api.", "desktop."),
}


def tool_classification():
    name = ToolDefinition.name
    return case(
        (ToolDefinition.execution_type.in_(["mcp", "plugin"]), "integrations"),
        *(
            (or_(*(name.startswith(prefix, autoescape=True) for prefix in prefixes)), key)
            for key, prefixes in _PREFIXES.items()
        ),
        (ToolDefinition.execution_type == "executor", "execution"),
        else_="general",
    )
