"""Frame evidence is a bounded pixel comparison, never live/quality acceptance."""
from io import BytesIO
import json
import struct
import zlib

from PIL import Image
import pytest

from bambu_mcp.visual import compare_frames


def frame(size=(4, 4), color=(20, 30, 40), changes=None):
    image = Image.new("RGB", size, color)
    for location, value in (changes or {}).items():
        image.putpixel(location, value)
    stream = BytesIO()
    image.save(stream, "PNG")
    return {"png": stream.getvalue(), "width": size[0], "height": size[1]}


def test_identical_frames_are_unchanged_but_never_prove_live_or_quality():
    original = frame()
    result = compare_frames(original, dict(original))
    assert result["comparison_status"] == "compared"
    assert result["outcome"] == "unchanged_pixels"
    assert result["changed_fraction"] == 0
    assert result["mean_abs_diff"] == 0
    assert result["first"]["sha256"] == result["second"]["sha256"]
    assert result["live_stream_verified"] is False
    assert result["print_quality_verified"] is False
    assert "uniform" in " ".join(result["warnings"])
    assert original == frame()
    assert "png" not in json.dumps(result)


def test_known_pixel_change_has_exact_fraction_and_mean():
    before = frame(color=(0, 0, 0))
    after = frame(color=(0, 0, 0), changes={(1, 1): (12, 24, 36)})
    result = compare_frames(before, after)
    assert result["outcome"] == "changed_pixels"
    assert result["changed_fraction"] == pytest.approx(1 / 16)
    assert result["significant_changed_fraction"] == pytest.approx(1 / 16)
    assert result["mean_abs_diff"] == pytest.approx(24 / 16)
    assert result["live_stream_verified"] is False


def test_noise_sized_changes_are_counted_without_claiming_motion():
    result = compare_frames(frame(), frame(color=(21, 31, 41)))
    assert result["changed_fraction"] == 1
    assert result["significant_changed_fraction"] == 0
    assert result["noise_tolerance_per_channel"] == 3
    assert result["print_quality_verified"] is False


def test_region_uses_original_image_pixels_and_ignores_outside_changes():
    before = frame()
    after = frame(changes={(3, 3): (255, 0, 0)})
    result = compare_frames(before, after, {"x": 0, "y": 0, "width": 2, "height": 2})
    assert result["changed_fraction"] == 0
    assert result["compared_pixels"] == 4
    assert result["region"] == {"x": 0, "y": 0, "width": 2, "height": 2}
    assert result["first"]["sha256"] != result["second"]["sha256"]


@pytest.mark.parametrize("first,second", [(None, None), ({}, frame()), (frame(), None)])
def test_missing_frames_are_unknown_without_guessing(first, second):
    result = compare_frames(first, second)
    assert result["comparison_status"] == "unknown"
    assert result["changed_fraction"] is None
    assert result["live_stream_verified"] is False


def test_dimension_change_is_unknown_and_never_resized():
    result = compare_frames(frame(), frame((5, 4)))
    assert result["comparison_status"] == "unknown"
    assert result["outcome"] == "unknown"
    assert result["changed_fraction"] is None
    assert result["first"]["width"] == 4
    assert result["second"]["width"] == 5
    assert any("dimensions" in warning for warning in result["warnings"])


@pytest.mark.parametrize("region", [
    {"x": True, "y": 0, "width": 2, "height": 2},
    {"x": 0, "y": 0, "width": 0, "height": 2},
    {"x": -1, "y": 0, "width": 2, "height": 2},
    {"x": 0, "y": 0, "width": 5, "height": 2},
    {"x": 0.5, "y": 0, "width": 2, "height": 2},
    {"x": 0, "y": 0, "width": 2},
    {"x": 0, "y": 0, "width": 2, "height": 2, "scale": 2},
])
def test_bad_region_is_rejected(region):
    with pytest.raises(ValueError, match="region"):
        compare_frames(frame(), frame(), region)


def test_declared_size_cannot_disagree_with_actual_png():
    wrong = frame()
    wrong["width"] = 9
    with pytest.raises(ValueError, match="dimensions"):
        compare_frames(wrong, frame())


def test_malformed_and_non_png_images_are_rejected():
    with pytest.raises(ValueError, match="PNG"):
        compare_frames({"png": b"not-an-image"}, frame())
    stream = BytesIO()
    Image.new("RGB", (4, 4)).save(stream, "JPEG")
    with pytest.raises(ValueError, match="PNG"):
        compare_frames({"png": stream.getvalue()}, frame())


def test_png_dimensions_are_bounded_before_decoding_pixel_data():
    # Keep real PNG framing/IDAT but declare oversized IHDR dimensions. Decoding
    # the inconsistent pixel stream would fail; the size guard must run first.
    payload = struct.pack(">IIBBBBB", 50000, 50000, 8, 2, 0, 0, 0)
    chunk = b"IHDR" + payload
    image = frame()["png"][:8] + struct.pack(">I", len(payload)) + chunk + struct.pack(">I", zlib.crc32(chunk)) + frame()["png"][33:]
    with pytest.raises(ValueError, match="limit"):
        compare_frames({"png": image}, frame())


def test_encoded_image_size_is_bounded_before_open(monkeypatch):
    import bambu_mcp.visual as visual
    monkeypatch.setattr(visual, "MAX_FRAME_BYTES", 4)
    with pytest.raises(ValueError, match="limit"):
        compare_frames(frame(), frame())


def test_alpha_channel_changes_are_not_silently_discarded():
    frames = []
    for alpha in (0, 255):
        stream = BytesIO()
        Image.new("RGBA", (2, 2), (0, 0, 0, alpha)).save(stream, "PNG")
        frames.append({"png": stream.getvalue()})
    result = compare_frames(*frames)
    assert result["changed_fraction"] == 1
    assert result["compared_channels"] == "RGBA"


def test_uniform_comparison_region_is_reported_even_in_nonuniform_frames():
    image = frame(changes={(3, 3): (100, 200, 0)})
    result = compare_frames(image, image, {"x": 0, "y": 0, "width": 2, "height": 2})
    assert not result["first"]["uniform"]
    assert result["first"]["region_uniform"] is True
    assert any("region is uniform" in warning for warning in result["warnings"])


def test_16_bit_pixels_cannot_be_truncated_into_an_unchanged_comparison():
    images = []
    for value in (300, 400):
        stream = BytesIO()
        Image.new("I;16", (2, 2), value).save(stream, "PNG")
        images.append({"png": stream.getvalue()})
    with pytest.raises(ValueError, match="unsupported.*precision"):
        compare_frames(*images)


def test_16_bit_rgb_png_is_rejected_even_when_pillow_reports_rgb_mode():
    def chunk(kind, payload):
        data = kind + payload
        return struct.pack(">I", len(payload)) + data + struct.pack(">I", zlib.crc32(data))
    header = struct.pack(">IIBBBBB", 1, 1, 16, 2, 0, 0, 0)
    pixels = b"\x00" + struct.pack(">HHH", 300, 400, 500)
    encoded = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")
    with Image.open(BytesIO(encoded)) as source:
        assert source.mode == "RGB"
    with pytest.raises(ValueError, match="unsupported.*precision"):
        compare_frames({"png": encoded}, frame((1, 1)))
