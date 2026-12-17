"""Cross-topic retrieval must not lose later corrections or escape the library."""
import json
from pathlib import Path
import pytest
from bambu_mcp.knowledge import Knowledge
from bambu_mcp.library import is_correction


@pytest.fixture
def corpus(tmp_path):
    root = tmp_path / "bambu-studio"
    baseline = root / "2026-10-19"
    baseline.mkdir(parents=True)
    (baseline / "parameter-index.json").write_text(json.dumps({"summary": {"installed_version": "02.08.04.57"}, "parameters": []}), encoding="utf8")
    (baseline / "base.md").write_text("# 基础\n原始参数。", encoding="utf8")
    for lane in ["ui-study", "bambu-filament-encyclopedia", "hardware-care"]:
        (root / ("2026-10-19-" + lane)).mkdir()
    (root / "2026-10-19-ui-study/faults.md").write_text("# 故障\n## PETG 拉丝\nPETG 先检查干燥，再区分渗料和回抽。\n## 翘边\n检查板面。", encoding="utf8")
    (root / "2026-10-19-ui-study/linked-corrections-and-call-method.md").write_text("# 后续更正\nTPU 85A 保留例外；流量分母不能套用耗材倍率。", encoding="utf8")
    (root / "2026-10-19-bambu-filament-encyclopedia/research-corrections.md").write_text("# 更正\nTPU 85A 的页面冲突尚未解决。", encoding="utf8")
    (root / "2026-10-19-bambu-filament-encyclopedia/materials.md").write_text("# TPU 85A\n旧卡未解决。", encoding="utf8")
    (root / "2026-10-19-hardware-care/maintenance.md").write_text("# 护理\nA1 先识别部件，再查润滑要求。", encoding="utf8")
    (root / "2026-10-19-bambu-filament-encyclopedia/coverage-index.json").write_text(json.dumps({
        "date": "2026-10-19", "installed_base_count": 1, "entries": [{"canonical_base_name": "Bambu TPU 85A", "aliases": ["TPU 85A"], "cards_anchor": "materials.md#tpu", "unresolved": ["compatibility conflict"], "physical_verified": False}], "additional_current_products": [], "physical_verified_combinations": 0}), encoding="utf8")
    return root, baseline


def test_dated_legacy_root_discovers_mainline_sibling_topics(corpus):
    root, baseline = corpus
    knowledge = Knowledge(baseline)
    result = knowledge.notes("PETG 拉丝")
    assert result["matches"][0]["name"] == "2026-10-19-ui-study/faults.md"
    assert result["matches"][0]["hits"][0]["line"] == 2
    assert knowledge.overview()["note_count"] == 6


def test_corrections_rank_before_old_card_and_are_returned_with_it(corpus):
    root, baseline = corpus
    result = Knowledge(baseline).notes("TPU 85A")
    assert result["matches"][0]["is_correction"] is True
    assert "2026-10-19-bambu-filament-encyclopedia/research-corrections.md" in result["related_corrections"]
    read = Knowledge(root).read_note("2026-10-19-bambu-filament-encyclopedia/materials.md")
    assert "2026-10-19-bambu-filament-encyclopedia/research-corrections.md" in read["related_corrections"]


def test_note_reading_paginates_without_changing_original(corpus):
    root, baseline = corpus
    path = root / "2026-10-19-ui-study/faults.md"
    before = path.read_bytes()
    result = Knowledge(root).read_note("2026-10-19-ui-study/faults.md", start_line=3, line_count=1)
    assert result["text"] == "PETG 先检查干燥，再区分渗料和回抽。"
    assert result["start_line"] == result["end_line"] == 3
    assert result["truncated"]
    assert path.read_bytes() == before


@pytest.mark.parametrize("name", ["../outside.md", "2026-10-19-ui-study/../../outside.md", "private.txt", "C:/secret.md"])
def test_library_read_requires_a_discovered_safe_document(corpus, name):
    root, baseline = corpus
    with pytest.raises(ValueError): Knowledge(root).read_note(name)


def test_junctions_do_not_add_other_directories_to_the_corpus(corpus, tmp_path):
    import _winapi
    root, baseline = corpus
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "stolen.md").write_text("private sentinel", encoding="utf8")
    _winapi.CreateJunction(str(outside), str(root / "2026-10-19-private"))
    result = Knowledge(root).notes("private sentinel")
    assert result["total"] == 0


def test_material_record_keeps_identity_uncertainty_and_evidence(corpus):
    root, baseline = corpus
    result = Knowledge(root).records("material", "TPU 85A", limit=5)
    assert result["total"] == 1
    record = result["records"][0]
    assert record["canonical_base_name"] == "Bambu TPU 85A"
    assert record["unresolved"] == ["compatibility conflict"]
    assert record["physical_verified"] is False
    assert result["current_hardware_verified"] is False
    assert result["source_date"] == "2026-10-19"


def test_search_pagination_keeps_all_matches_reachable(corpus):
    root, baseline = corpus
    first = Knowledge(root).notes("", limit=2, offset=0)
    second = Knowledge(root).notes("", limit=2, offset=first["next_offset"])
    assert first["total"] == 6
    assert not ({r["name"] for r in first["matches"]} & {r["name"] for r in second["matches"]})


def test_unique_legacy_basename_remains_readable(corpus):
    root, baseline = corpus
    assert "原始参数" in Knowledge(baseline).read_note("base.md")["text"]


def test_preview_is_not_misclassified_as_a_review_correction():
    assert not is_correction("2026-10-19/04-support-multimaterial-preview.md")


def test_diagnostic_heading_outranks_incidental_postprocessing_mention(corpus):
    root, baseline = corpus
    (root / "2026-10-19-hardware-care/a-incidental.md").write_text("# 后处理\nPETG 拉丝可能要打磨。", encoding="utf8")
    result = Knowledge(root).notes("PETG 拉丝")
    assert result["matches"][0]["name"] == "2026-10-19-ui-study/faults.md"
