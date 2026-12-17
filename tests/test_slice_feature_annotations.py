"""Annotation counts are file evidence, never extrusion or print acceptance."""
from hashlib import md5, sha256
from io import BytesIO
from pathlib import Path
import zipfile

import pytest

from bambu_mcp.slices import inspect_slice, scan_gcode


PAIR = b"; Z_HEIGHT: 0.2\n; LAYER_HEIGHT: 0.2\n"
SECOND_PAIR = b"; Z_HEIGHT: 0.36\n; LAYER_HEIGHT: 0.16\n"


def annotations(code, layer_limit=50):
    return scan_gcode(BytesIO(code), layer_limit)["feature_annotations"]


def counts(summary):
    return {(e["kind"], e["label"]):
            (e["all"], e["before_first_recognized_layer"], e["first_recognized_layer"])
            for e in summary["entries"]}


def test_purge_labels_are_separate_from_first_recognized_layer():
    code = (b"; FEATURE: Custom\nG1 E3\n; FEATURE: Brim\n" + PAIR
            + b"; FEATURE: Brim\nG1 X1 E0\n; FEATURE: Outer wall\n" + SECOND_PAIR
            + b"; FEATURE: Outer wall\n")
    summary = annotations(code)
    assert counts(summary) == {
        ("FEATURE", "Custom"): (1, 1, 0),
        ("FEATURE", "Brim"): (2, 1, 1),
        ("FEATURE", "Outer wall"): (2, 0, 1),
    }
    assert summary["totals"]["FEATURE"] == {
        "all": 5, "before_first_recognized_layer": 2, "first_recognized_layer": 2,
    }
    assert summary["evidence"] == "annotation_occurrences_not_extrusion_or_physical_quality"
    assert summary["scope"] == "whole_gcode_not_per_object"


def test_feature_and_type_labels_do_not_collapse_together():
    summary = annotations(PAIR + b"; FEATURE: Brim\n;TYPE:Brim\n; TYPE: Unknown future role\n")
    assert counts(summary) == {
        ("FEATURE", "Brim"): (1, 0, 1),
        ("TYPE", "Brim"): (1, 0, 1),
        ("TYPE", "Unknown future role"): (1, 0, 1),
    }
    assert summary["totals"]["TYPE"]["all"] == 2
    assert summary["totals"]["FEATURE"]["all"] == 1


def test_brim_label_without_extrusion_is_still_only_a_label(tmp_path):
    path = tmp_path / "zero-extrusion.gcode"
    code = PAIR + b"; FEATURE: Brim\nG0 X10 Y10\nG1 X11 Y10 E0\n"
    path.write_bytes(code)
    report = inspect_slice(path)
    assert counts(report["plates"][0]["toolpath"]["feature_annotations"])[("FEATURE", "Brim")] == (1, 0, 1)
    assert report["print_ready"] is False
    assert report["physical_verified"] is False
    assert path.read_bytes() == code


def test_only_adjacent_recognized_layer_pair_changes_phase():
    code = (b"; LAYER_HEIGHT: 0.2\n; FEATURE: A\n; Z_HEIGHT: 0.2\n; FEATURE: B\n"
            b"; LAYER_HEIGHT: 0.2\n; FEATURE: C\n" + PAIR
            + b"; FEATURE: D\n; Z_HEIGHT: 0.36\n; FEATURE: E\n; LAYER_HEIGHT: 0.16\n"
            + b"; FEATURE: F\n" + SECOND_PAIR + b"; FEATURE: G\n")
    assert counts(annotations(code)) == {
        ("FEATURE", "A"): (1, 1, 0), ("FEATURE", "B"): (1, 1, 0),
        ("FEATURE", "C"): (1, 1, 0), ("FEATURE", "D"): (1, 0, 1),
        ("FEATURE", "E"): (1, 0, 1), ("FEATURE", "F"): (1, 0, 1),
        ("FEATURE", "G"): (1, 0, 0),
    }


def test_layer_sample_limit_does_not_truncate_annotation_counts():
    code = PAIR + b"; FEATURE: A\n" + SECOND_PAIR + b"; FEATURE: A\n; FEATURE: B\n"
    assert counts(annotations(code, layer_limit=1)) == {
        ("FEATURE", "A"): (2, 0, 1), ("FEATURE", "B"): (1, 0, 0),
    }


def test_no_recognized_layers_retains_pre_layer_annotation_counts():
    summary = annotations(b"; TYPE: Custom purge\n; FEATURE: Brim\nG1 E1\n")
    assert counts(summary) == {("TYPE", "Custom purge"): (1, 1, 0), ("FEATURE", "Brim"): (1, 1, 0)}


def test_no_annotations_produces_empty_bounded_summary():
    summary = annotations(PAIR + b"G1 X1 E1\n")
    assert summary["entries"] == []
    assert summary["totals"] == {
        "FEATURE": {"all": 0, "before_first_recognized_layer": 0, "first_recognized_layer": 0},
        "TYPE": {"all": 0, "before_first_recognized_layer": 0, "first_recognized_layer": 0},
    }


@pytest.mark.parametrize("control", ["\x00", "\t", "\x1b", "\x7f", "\x85", "\u202e"])
def test_control_characters_in_annotation_labels_are_rejected(control):
    with pytest.raises(ValueError, match="annotation.*control"):
        annotations(("; FEATURE: " + control + "Brim\n").encode())


@pytest.mark.parametrize("label", ["", " " * 3, "X" * 129])
def test_invalid_label_length_is_rejected_instead_of_truncated(label):
    with pytest.raises(ValueError, match="annotation.*label"):
        annotations((";TYPE:" + label + "\n").encode())


def test_maximum_label_length_preserves_unknown_unicode_label():
    label = "材" * 128
    assert counts(annotations(("; FEATURE: " + label + "\n").encode())) == {("FEATURE", label): (1, 1, 0)}


def test_unique_kind_label_limit_counts_type_and_feature_separately():
    code = b"".join(f"; FEATURE: Label {i}\n".encode() for i in range(63)) + b";TYPE:Label 0\n"
    summary = annotations(code + b";TYPE:Label 0\n")
    assert len(summary["entries"]) == 64
    assert counts(summary)[("TYPE", "Label 0")] == (2, 2, 0)
    with pytest.raises(ValueError, match="annotation.*64"):
        annotations(code + b";TYPE:Label 1\n")


def test_lookalikes_are_not_counted_as_labels():
    summary = annotations(b"; feature: Brim\n; FEATURE_COUNT: 2\nG1 X1 ;TYPE: Brim\n;TYPE Brim\n")
    assert summary["entries"] == []


def test_summaries_do_not_change_gcode_or_archive_hashes(tmp_path):
    code = PAIR + b"; FEATURE: Brim\nG1 X2 E0\n"
    path = tmp_path / "unchanged.gcode.3mf"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Metadata/plate_1.gcode", code)
        archive.writestr("Metadata/plate_1.gcode.md5", md5(code).hexdigest())
    original = path.read_bytes()
    report = inspect_slice(path)
    assert report["sha256"] == sha256(original).hexdigest()
    toolpath = report["plates"][0]["toolpath"]
    assert toolpath["sha256"] == sha256(code).hexdigest()
    assert toolpath["md5"] == md5(code).hexdigest()
    assert report["plates"][0]["checks"]["md5_matches"] is True
    assert toolpath["feature_annotations"]["entries"]
    assert path.read_bytes() == original


def test_inspection_still_rejects_file_changed_during_read(tmp_path, monkeypatch):
    from bambu_mcp.projects import ProjectFiles
    path = tmp_path / "changed.gcode"
    path.write_bytes(PAIR + b"; FEATURE: Brim\n")
    calls = iter(["before", "after"])
    monkeypatch.setattr(ProjectFiles, "_hash", lambda _: next(calls))
    with pytest.raises(ValueError, match="changed during inspection"):
        inspect_slice(path)
