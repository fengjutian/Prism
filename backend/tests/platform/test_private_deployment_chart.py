"""Helm chart contract for the single-replica private deployment baseline."""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
CHART = REPO_ROOT / "deploy" / "helm" / "prism"


def _text(name: str) -> str:
    return (CHART / "templates" / name).read_text(encoding="utf-8")


def test_chart_metadata_and_single_replica_defaults():
    chart = yaml.safe_load((CHART / "Chart.yaml").read_text(encoding="utf-8"))
    values = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))
    assert chart["apiVersion"] == "v2"
    assert chart["name"] == "prism"
    assert values["replicaCount"] == 1
    assert values["migrations"]["enabled"] is False
    assert (CHART / "README.md").is_file()


def test_chart_has_required_workloads_and_probes():
    for name in (
        "deployment.yaml",
        "deployment-frontend.yaml",
        "service.yaml",
        "ingress.yaml",
        "configmap.yaml",
        "job-migrate.yaml",
        "pdb.yaml",
        "_helpers.tpl",
    ):
        assert (CHART / "templates" / name).is_file(), name
    backend = _text("deployment.yaml")
    frontend = _text("deployment-frontend.yaml")
    assert "/livez" in backend or "probes.livenessPath" in backend
    assert "/readyz" in backend or "probes.readinessPath" in backend
    assert "SKIP_MIGRATIONS" in backend
    assert "backend" in _text("service.yaml")
    assert "frontend" in frontend
    assert "RUN_STREAM_BACKEND" in _text("configmap.yaml")
    assert "REDIS_URL" in _text("configmap.yaml")
    assert "sessionAffinity" in frontend


def test_migration_job_is_a_helm_hook_and_secret_is_not_rendered():
    job = _text("job-migrate.yaml")
    assert "helm.sh/hook: pre-install,pre-upgrade" in job
    assert "alembic" in job
    assert "secretRef" in job
    assert "secretRef" in _text("deployment.yaml")
    assert not (CHART / "templates" / "secret.yaml").exists()
