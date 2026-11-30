"""Exact owner prompt delivery and immutable in-flight Astro contracts."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from bot.services.astro_report_pipeline import (
    _expand_period_sections,
    load_report_plan,
    report_fingerprint,
)
from bot.services.astro_report_worker import resolve_astro_job_plan
from tests.test_astro_seven_complete_reports import fixtures

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "bot/astro_report_plans.json"
ARCHIVE = ROOT / "bot/astro_report_plans_pre_20261130_legacy.json"
SERVICES = ("compatibility", "karma", "year", "month", "solar", "lunar")


@pytest.mark.parametrize("service", SERVICES)
def test_exact_new_owner_instruction_is_active_and_isolated(service):
    raw = json.loads(CONFIG.read_text(encoding="utf-8"))
    item = raw["services"][service]
    source = (ROOT / f"docs/astro/{service}-system-owner-20261130.md").read_text(encoding="utf-8")
    plan = load_report_plan(service)
    assert item["service_instructions"] == source
    assert item["source_spec"] == f"docs/astro/{service}-system-owner-20261130.md"
    assert plan.version == f"4.0.0-owner-{service}-20261130"
    assert source in plan.system_prompt
    assert plan.system_prompt.startswith(raw["system_prompt"])
    assert plan.system_prompt.endswith(raw["system_prompt"])
    for other in ("natal", *SERVICES):
        if other != service:
            assert source not in load_report_plan(other).system_prompt


@pytest.mark.parametrize("service", SERVICES)
@pytest.mark.parametrize("per_generation", [False, True])
def test_pre_update_signed_jobs_resume_exact_old_plan(service, per_generation):
    legacy = load_report_plan(service, path=ARCHIVE)
    current = load_report_plan(service)
    assert legacy.version != current.version
    facts = fixtures(service)
    secret, owner, job_id = "fixture-only-owner-prompt-hmac", 42, "a" * 32
    generation = job_id if per_generation else None
    signature = report_fingerprint(
        owner_id=owner, plan=legacy, facts=facts,
        secret=secret, generation_id=generation,
    )
    job = SimpleNamespace(service_id=service, owner_id=owner, job_id=job_id,
                          facts=facts, fingerprint=signature)
    resolved, generation_id = resolve_astro_job_plan(job, secret)
    assert resolved == legacy
    assert generation_id == generation
    job.fingerprint = "0" * 64
    with pytest.raises(ValueError, match="template changed"):
        resolve_astro_job_plan(job, secret)


@pytest.mark.parametrize("service,count,prefix", [
    ("year", 12, "month_"),
    ("solar", 12, "solar_month_"),
    ("lunar", 29, "day_"),
])
def test_all_periods_precede_final_recommendations(service, count, prefix):
    plan = load_report_plan(service)
    sections = _expand_period_sections(plan, fixtures(service))
    assert len(sections) == len(plan.sections) + count
    assert sum(section.id.startswith(prefix) for section in sections) == count
    assert sections[-1] == plan.sections[-1]


def test_month_uses_ten_requested_topics_and_closing_summary_not_extra_daily_calls():
    plan = load_report_plan("month")
    assert len(plan.sections) == 11
    assert plan.dynamic_period is None
    assert _expand_period_sections(plan, fixtures("month")) == plan.sections
    assert any("Важные даты" in section.title for section in plan.sections)
    assert "три главных совета" in plan.sections[-1].instruction
