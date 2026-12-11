"""Shared schemas (agentic/schemas.py): defaults, validation, tag normalisation, JSON round-trips, mock mode."""
import asyncio

import pytest
from pydantic import ValidationError

from agentic import schemas as S
from gateway import acall

ALL = [S.Claim, S.ClaimVerdict, S.Issue, S.VerifyReport, S.Finding, S.Requirement, S.DraftSection,
       S.GuardDecision, S.ToolCall, S.ToolResult, S.Plan]


@pytest.mark.parametrize("schema", ALL, ids=lambda s: s.__name__)
def test_every_schema_validates_from_empty(schema):
    """The gateway's mock mode returns Schema.model_validate({}): every shared schema must accept it."""
    schema.model_validate({})


@pytest.mark.parametrize("schema", ALL, ids=lambda s: s.__name__)
def test_json_round_trip(schema):
    obj = schema.model_validate({})
    assert schema.model_validate_json(obj.model_dump_json()) == obj


def test_plan_and_textanswer_are_the_gateways_own():
    import gateway
    assert S.Plan is gateway.Plan and S.TextAnswer is gateway.TextAnswer


def test_tags_are_normalised():
    c = S.Claim(text="x", tags=["[s1]", " S2-r ", "S1"])
    assert c.tags == ["S1", "S2-R"]                     # bracket/case/space fixed, duplicate dropped
    assert S.Finding(tags="[S3], S4").tags == ["S3", "S4"]
    assert S.DraftSection(tags=None).tags == []


def test_finding_round_trip_with_content():
    f = S.Finding(clause_id="clause 3", clause_text="«La durée est de 99 ans»", requirement="max 33 ans",
                  label="non_compliant", tags=["S1"], explanation="dépasse la durée", suggestion="33 ans")
    again = S.Finding.model_validate_json(f.model_dump_json())
    assert again == f and again.label == "non_compliant"


@pytest.mark.parametrize("schema,bad", [
    (S.Finding, {"label": "illegal"}),
    (S.ClaimVerdict, {"verdict": "maybe"}),
    (S.GuardDecision, {"category": "spam"}),
    (S.GuardDecision, {"language": "en"}),
    (S.Issue, {"kind": "typo"}),
    (S.ToolCall, {"arguments": "not a dict"}),
    (S.Requirement, {"tags": 5}),
    (S.Claim, {"tags": [1, 2]}),
])
def test_invalid_values_are_rejected(schema, bad):
    with pytest.raises(ValidationError):
        schema.model_validate(bad)


def test_verify_report_ok():
    assert S.VerifyReport().ok
    assert S.VerifyReport(verdicts=[{"verdict": "supported"}, {"verdict": "not_checked"}]).ok
    assert not S.VerifyReport(verdicts=[{"verdict": "partial"}]).ok
    assert not S.VerifyReport(issues=[{"kind": "unknown_tag", "tag": "S9"}]).ok


def test_guard_default_lets_mock_runs_through():
    g = S.GuardDecision()
    assert g.allowed and g.category == "in_scope"


def test_schemas_work_through_the_gateway_in_mock_mode(monkeypatch, tmp_path):
    monkeypatch.setenv("MODEL", "mock")
    monkeypatch.setenv("LLM_CACHE", str(tmp_path))
    out = asyncio.run(acall("guard", "s", "u", S.GuardDecision))
    assert isinstance(out, S.GuardDecision) and out.allowed
    rep = asyncio.run(acall("verify", "s", "u", S.VerifyReport))
    assert rep.ok
