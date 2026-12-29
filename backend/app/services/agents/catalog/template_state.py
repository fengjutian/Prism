"""Immutable baseline for template comparison. Never snapshot secrets or authorizations."""

import hashlib
import json
from datetime import UTC, datetime


def snapshot(template):
    expert = template.expert
    fields = {
        "description": template.description,
        "system_prompt": template.content,
        "skill_names": list(expert.skills) if expert else [],
        "tool_names": list(expert.tools) if expert else [],
        "welcome_message": expert.welcome_message if expert else "",
        "quick_prompts": [
            {key: getattr(item, key) for key in ("title", "prompt", "icon", "color")}
            for item in (expert.quick_prompts if expert else [])
        ],
    }
    if expert and expert.tool_packages:
        fields["tool_packages"] = list(expert.tool_packages)
    encoded = json.dumps(fields, sort_keys=True).encode()
    return {
        "slug": template.slug,
        "locale": template.locale,
        "version": hashlib.sha256(encoded).hexdigest()[:16],
        "synced_at": datetime.now(UTC).isoformat(),
        "mode": "manual",
        "baseline": fields,
    }
