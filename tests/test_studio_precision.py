import io
from pathlib import Path

import pytest
from bambu_mcp.slices import _plate, scan_gcode, inspect_slice


def fixture(header="20.01", version="02.09.02.65", last="20.008", second_h="0.156374", duplicate=""):
    lines = [f"; BambuStudio {version}", f"; max_z_height: {header}", duplicate, "; total layer number: 3",
             "; Z_HEIGHT: 10.0958", "; LAYER_HEIGHT: 0.155455",
             "; Z_HEIGHT: 10.2522", f"; LAYER_HEIGHT: {second_h}",
             f"; Z_HEIGHT: {last}", "; LAYER_HEIGHT: 9.7558"]
    return _plate(1,scan_gcode(io.BytesIO(("\n".join(lines)+"\n").encode()),1),{})


def test_native_29_rounding_is_reported():
    r = fixture()
    assert r["checks"]["z_matches_header"]
    assert r["annotation_precision"]["layer_rounding_count"] == 1
    assert r["annotation_precision"]["z_delta_mm"] == .002
    assert r["annotation_precision"]["z_matches_by_studio_rounding"] is True
    assert not r["issues"]


@pytest.mark.parametrize("kwargs", [
    {"header":"20.00"}, {"header":"20.02"}, {"header":"20.010"},
    {"last":"20.005"}, {"last":"20.015"}, {"version":"02.08.04.57"},
    {"version":"02.09.02.66"}, {"duplicate":"; max_z_height: 20.01"},
    {"duplicate":"; BambuStudio 02.09.02.65"},
])
def test_no_inferred_precision_for_ambiguous_conflicting_or_wrong_headers(kwargs):
    r = fixture(**kwargs)
    assert not r["checks"]["z_matches_header"]


def test_corrupted_layer_height_still_reported_even_if_header_matches():
    row = fixture(second_h="0.1554")
    assert row["checks"]["z_matches_header"] is True
    assert "layer_height_annotations_need_review" in row["issues"]


def test_preserve_decimals_in_other_generators():
    row = fixture(version="02.08.04.57")
    assert row["annotation_precision"]["layer_rounding_count"] == 0
    assert row["toolpath"]["height_annotation_mismatches"]


def test_real_regression_variable_layer_annotations():
    p = Path(__file__).resolve().parents[1] / "artifacts/native-20261213-r2/assays/native-slices/variable-ui/out/slice.gcode.3mf"
    if not p.exists():
        pytest.skip("native assay not in package")
    row = inspect_slice(p,1,70)["plates"][0]
    assert all(row["checks"].values()) and not row["issues"]
    assert row["toolpath"]["layer_count"] == 125 and row["toolpath"]["min_layer_height_mm"] < .156
    assert row["annotation_precision"]["layer_rounding_count"] == 4
