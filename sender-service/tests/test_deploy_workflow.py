"""Регрессии безопасного порядка production-деплоя."""

from pathlib import Path
import pytest


def test_migration_finishes_before_runtime_containers_are_recreated() -> None:
    repository = Path(__file__).resolve().parents[1]
    workflow_path = repository / ".github" / "workflows" / "deploy.yml"
    if not workflow_path.is_file() and not (repository / ".git").exists():
        pytest.skip("CI workflow is absent from the deployed source package; run this check in the repository checkout")
    workflow = workflow_path.read_text(encoding="utf-8")

    migration = '"${COMPOSE[@]}" run --rm --no-deps -T migrate'
    runtime = '"${COMPOSE[@]}" up -d --no-build --no-deps --remove-orphans'

    assert workflow.index(migration) < workflow.index(runtime)
    assert "sender-service sender-worker sender-scheduler" in workflow
