"""
Tests for RCA display formatting in apis_v1/helpers.py.

Covers format_root_cause_analysis_content() (individual alerts) and
format_group_root_cause_analysis_content() (alert groups) with both legacy
markdown and structured-JSON (incident-intelligence) stored RCA content, to
guard against the structured JSON ever being rendered to users as a raw blob.
"""
from types import SimpleNamespace

from src.server.apis_v1.helpers import (
    format_group_root_cause_analysis_content,
    format_root_cause_analysis_content,
)
from src.server.models.api.enums import Status

STRUCTURED_JSON_RCA = (
    '```json\n{"root_cause_summary":"Memory spike from traffic",'
    '"evidence_collected":["Memory increased from 112MB to 146MB"],'
    '"confidence_level":"High","confidence_reasoning":"Clear evidence",'
    '"resolution_steps":["Scale service horizontally"]}\n```'
)

LEGACY_MARKDOWN_RCA = (
    "# Alert Investigation Summary\n\n## Facts Collected\n\n"
    "### Application Layer\n- **Finding**: Something happened\n\n"
    "## Conclusion\n\n**Root Cause**: Something\n**Analysis**: Because of something"
)


def test_format_root_cause_analysis_content_reformats_structured_json():
    triage = SimpleNamespace(status=Status.SUCCESS, root_cause_summary=STRUCTURED_JSON_RCA)

    content = format_root_cause_analysis_content(triage)

    assert "```" not in content
    assert "## Conclusion" in content
    assert "**Root Cause**: Memory spike from traffic" in content


def test_format_root_cause_analysis_content_leaves_legacy_markdown_unchanged():
    triage = SimpleNamespace(status=Status.SUCCESS, root_cause_summary=LEGACY_MARKDOWN_RCA)

    content = format_root_cause_analysis_content(triage)

    assert content == LEGACY_MARKDOWN_RCA


def test_format_root_cause_analysis_content_handles_no_triage():
    assert "Not started" in format_root_cause_analysis_content(None)


def test_format_group_root_cause_analysis_content_reformats_structured_json():
    group = SimpleNamespace(triage_status="completed", root_cause_summary=STRUCTURED_JSON_RCA)

    content = format_group_root_cause_analysis_content(group)

    assert "```" not in content
    assert "## Conclusion" in content
    assert "**Root Cause**: Memory spike from traffic" in content


def test_format_group_root_cause_analysis_content_leaves_legacy_markdown_unchanged():
    group = SimpleNamespace(triage_status="completed", root_cause_summary=LEGACY_MARKDOWN_RCA)

    content = format_group_root_cause_analysis_content(group)

    assert content == LEGACY_MARKDOWN_RCA


def test_format_group_root_cause_analysis_content_handles_missing_summary():
    group = SimpleNamespace(triage_status="completed", root_cause_summary=None)

    content = format_group_root_cause_analysis_content(group)

    assert "No root cause summary available" in content
