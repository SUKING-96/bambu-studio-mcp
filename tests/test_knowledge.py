"""Catch unsafe file selection and treating source schema as recommended settings."""
import json
import pytest
from bambu_mcp.knowledge import Knowledge


@pytest.fixture
def knowledge(tmp_path):
    (tmp_path / "parameter-index.json").write_text(json.dumps({
        "summary": {"installed_version": "02.08.04.57"},
        "parameters": [{"key": "layer_height", "classification": "literal_source_definition",
                        "definitions": [{"label_zh": "层高", "unit": "mm",
                            "schema_bounds_not_recommended_settings": {"min": 0}}],
                        "sample_occurrences_not_resolved_values": []}]}), encoding="utf-8")
    (tmp_path / "02-quality.md").write_text("# 质量\n\n层高需要结合喷嘴。\n", encoding="utf-8")
    (tmp_path / "private.txt").write_text("secret", encoding="utf-8")
    return Knowledge(tmp_path)


def test_search_supports_chinese_and_preserves_evidence_boundary(knowledge):
    result = knowledge.parameters("层高")
    assert result["matches"][0]["key"] == "layer_height"
    assert result["evidence"] == "offline_index_not_live_effective_settings"
    assert result["version"] == "02.08.04.57"


def test_details_do_not_promote_bounds_to_recommendations(knowledge):
    result = knowledge.parameter("layer_height")
    assert result["parameter"]["definitions"][0]["schema_bounds_not_recommended_settings"] == {"min": 0}
    assert "recommended" not in result["parameter"]


@pytest.mark.parametrize("name", ["../private.txt", "private.txt", "parameter-index.json", "C:/secret.md"])
def test_note_reader_only_reads_listed_markdown_notes(knowledge, name):
    with pytest.raises(ValueError):
        knowledge.read_note(name)


def test_notes_can_be_searched_and_read_without_writing(knowledge):
    result = knowledge.notes("喷嘴")
    assert result["matches"][0]["name"] == "02-quality.md"
    assert "层高需要结合喷嘴" in knowledge.read_note("02-quality.md")["text"]


def test_parameter_catalog_paginates_the_offline_union_with_its_boundary(knowledge):
    result = knowledge.catalog(offset=0, limit=1)
    assert result["parameters"][0]["key"] == "layer_height"
    assert result["total"] == 1
    assert result["next_offset"] is None
    assert "not_ui_coverage" in result["evidence"]
    assert knowledge.catalog(offset=1, limit=1)["parameters"] == []
