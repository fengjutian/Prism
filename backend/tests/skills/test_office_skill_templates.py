"""Skill-package custom templates can be mounted into the Office executor."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.errors import AppError
from app.db.session import SessionLocal
from app.models.entities import Agent, Skill
from app.services.artifacts.service import ArtifactStore, resolve_input_mounts
from app.services.storage import get_storage_backend

KEY = "skills/default/custom-deck/templates/deck.pptx"
DECLARATION = {
    "inputs": [
        {
            "argument": "pptx_template",
            "target": "input/deck-template.pptx",
            "source": "skill",
        }
    ]
}


def test_skill_package_template_mount_requires_bound_agent(client, agent):
    backend = get_storage_backend()
    backend.write_bytes(KEY, b"pptx-template")
    try:
        with SessionLocal() as db:
            db.add(
                Skill(
                    name="custom-deck",
                    description="自定义模板",
                    instructions="使用技能包模板",
                    package_dir="skills/default/custom-deck",
                    package_source="hub:custom-deck",
                )
            )
            row = db.get(Agent, agent["id"])
            assert row is not None
            row.skill_names = ["custom-deck"]
            db.commit()

            mounts = resolve_input_mounts(
                ArtifactStore(db),
                DECLARATION,
                {"pptx_template": "custom-deck:templates/deck.pptx"},
                db=db,
                agent_id=agent["id"],
            )
            assert Path(mounts[0]["source"]).read_bytes() == b"pptx-template"

            with pytest.raises(AppError):
                resolve_input_mounts(
                    ArtifactStore(db),
                    DECLARATION,
                    {"pptx_template": "custom-deck:templates/deck.pptx"},
                    db=db,
                    agent_id="another-agent",
                )
    finally:
        backend.delete(KEY)
