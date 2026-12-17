"""Read-only paired capture orchestration never changes the desktop."""
from copy import deepcopy

import pytest

from bambu_mcp.core import GuardError, Session
from test_core import FakeDesktop


@pytest.fixture
def scene(monkeypatch):
    desktop = FakeDesktop()
    desktop.state["window"].update(process_started=123.5, client_rect=[10, 20, 810, 620])
    captures, comparisons, sleeps = [], [], []
    original = desktop.observe

    def observe(hwnd, screenshot=False):
        captures.append((hwnd, screenshot))
        return original(hwnd, screenshot)

    def compare(first, second, region=None):
        comparisons.append((deepcopy(first), deepcopy(second), region))
        return {"comparison_status": "unchanged", "different_pixels": 0}

    desktop.observe = observe
    monkeypatch.setattr("bambu_mcp.visual.compare_frames", compare, raising=False)
    monkeypatch.setattr("bambu_mcp.core.time.sleep", lambda seconds: sleeps.append(seconds))
    return desktop, captures, comparisons, sleeps


def test_two_read_only_captures_use_exact_hwnd_and_return_second_observation(scene):
    desktop, captures, comparisons, sleeps = scene
    session = Session(desktop)
    region = {"x": 1, "y": 2, "width": 10, "height": 20}
    result = session.compare_view(42, region=region, interval_seconds=0.25)
    assert captures == [(42, True), (42, True)]
    assert sleeps == [0.25]
    assert len(comparisons) == 1 and comparisons[0][2] == region
    assert result["comparison_status"] == "unchanged"
    assert result["comparison"]["different_pixels"] == 0
    assert result["observation"]["window"]["hwnd"] == 42
    assert result["observation"]["image"]["png"] == b"test png"
    assert "not_camera_liveness" in result["evidence"]
    assert desktop.events == []


@pytest.mark.parametrize("interval", [True, False, -0.1, 3.01, 10**400, float("nan"), float("inf"), "1", None])
def test_bad_interval_is_rejected_before_capture(scene, interval):
    desktop, captures, comparisons, sleeps = scene
    with pytest.raises(GuardError, match="interval"):
        Session(desktop).compare_view(42, interval_seconds=interval)
    assert captures == comparisons == sleeps == desktop.events == []


@pytest.mark.parametrize("key", ["pid", "process_started", "exe", "hwnd", "app_version", "client_rect"])
def test_identity_change_returns_unknown_without_comparing_pixels(scene, monkeypatch, key):
    desktop, captures, comparisons, sleeps = scene
    original = desktop.observe

    def observe(hwnd, screenshot=False):
        result = original(hwnd, screenshot)
        if len(captures) == 2:
            result["window"][key] = "different"
        return result

    desktop.observe = observe
    result = Session(desktop).compare_view(42, interval_seconds=0)
    assert result["comparison_status"] == "unknown"
    assert key in result["reason"]
    assert len(captures) == 2 and comparisons == [] and desktop.events == []


def test_missing_identity_metadata_is_unknown(scene):
    desktop, captures, comparisons, sleeps = scene
    desktop.state["window"].pop("process_started")
    result = Session(desktop).compare_view(42, interval_seconds=0)
    assert result["comparison_status"] == "unknown"
    assert "process_started" in result["reason"]
    assert comparisons == [] and desktop.events == []


@pytest.mark.parametrize("when", ["before", "after_first", "after_sleep", "after_second"])
def test_cancellation_never_continues_capture_or_keeps_actionable_snapshot(scene, monkeypatch, when):
    desktop, captures, comparisons, sleeps = scene
    cancelled = [when == "before"]
    original = desktop.observe

    def observe(hwnd, screenshot=False):
        result = original(hwnd, screenshot)
        if (when == "after_first" and len(captures) == 1
                or when == "after_second" and len(captures) == 2):
            cancelled[0] = True
        return result

    def sleep(seconds):
        sleeps.append(seconds)
        if when == "after_sleep": cancelled[0] = True

    desktop.observe = observe
    monkeypatch.setattr("bambu_mcp.core.time.sleep", sleep)
    session = Session(desktop)
    with pytest.raises(GuardError, match="cancelled"):
        session.compare_view(42, _cancelled=lambda: cancelled[0])
    assert session._current is None
    assert len(captures) == {"before": 0, "after_first": 1, "after_sleep": 1, "after_second": 2}[when]
    assert comparisons == [] and desktop.events == []


@pytest.mark.parametrize("capture_number", [1, 2])
def test_capture_failure_stops_without_input_or_retry(scene, capture_number):
    desktop, captures, comparisons, sleeps = scene
    original = desktop.observe

    def observe(hwnd, screenshot=False):
        result = original(hwnd, screenshot)
        if len(captures) == capture_number:
            raise GuardError("window hidden or unavailable")
        return result

    desktop.observe = observe
    result = Session(desktop).compare_view(42, interval_seconds=0)
    assert result["comparison_status"] == "unknown"
    assert result["stage"] == ("first_capture" if capture_number == 1 else "second_capture")
    assert len(captures) == capture_number and comparisons == [] and desktop.events == []


def test_visual_comparison_unknown_is_propagated_without_claiming_live_camera(scene, monkeypatch):
    desktop, captures, comparisons, sleeps = scene
    monkeypatch.setattr("bambu_mcp.visual.compare_frames", lambda *args, **kwargs: {
        "comparison_status": "unknown", "reason": "blank or uniform capture",
        "camera_liveness_verified": False,
    })
    result = Session(desktop).compare_view(42, interval_seconds=0)
    assert result["comparison_status"] == "unknown"
    assert result["comparison"]["camera_liveness_verified"] is False
    assert desktop.events == []


def test_capture_orchestration_integrates_real_png_comparison_without_live_claim(monkeypatch):
    from io import BytesIO
    from PIL import Image

    desktop = FakeDesktop()
    desktop.state["window"].update(process_started=123.5, client_rect=[10, 20, 810, 620])
    captures = []
    original = desktop.observe

    def observe(hwnd, screenshot=False):
        state = original(hwnd, False)
        captures.append(hwnd)
        image = Image.new("RGB", (8, 8), "black")
        image.putpixel((0, 0), (255, 255, 255))
        if len(captures) == 2:
            image.putpixel((2, 2), (255, 0, 0))
        stream = BytesIO()
        image.save(stream, "PNG")
        state["image"] = {"png": stream.getvalue(), "width": 8, "height": 8}
        return state

    desktop.observe = observe
    monkeypatch.setattr("bambu_mcp.core.time.sleep", lambda seconds: None)
    result = Session(desktop).compare_view(
        42, region={"x": 1, "y": 1, "width": 4, "height": 4}, interval_seconds=0)
    assert result["comparison_status"] == "compared"
    comparison = result["comparison"]
    assert comparison["outcome"] == "changed_pixels"
    assert comparison["changed_fraction"] == 1 / 16
    assert comparison["live_stream_verified"] is False
    assert comparison["print_quality_verified"] is False
    assert captures == [42, 42] and desktop.events == []
