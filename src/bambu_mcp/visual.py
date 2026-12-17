"""Debug overlays for client-side vision; never edits the actual application."""
from io import BytesIO
import hashlib
import warnings
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat, UnidentifiedImageError


MAX_FRAME_BYTES = 32 * 1024 * 1024
MAX_FRAME_PIXELS = 16 * 1024 * 1024


def _read_frame(image):
    """Reject oversized dimensions before pixel decode; return no encoded image."""
    encoded = image["png"]
    if not isinstance(encoded, bytes):
        raise ValueError("frame PNG must be bytes")
    if len(encoded) > MAX_FRAME_BYTES:
        raise ValueError("frame encoded size exceeds limit")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(encoded)) as source:
                if source.format != "PNG":
                    raise ValueError("frame must contain a PNG")
                width, height = source.size
                if width < 1 or height < 1 or width * height > MAX_FRAME_PIXELS:
                    raise ValueError("frame dimensions exceed pixel limit")
                # Current desktop captures use <=8-bit PNG samples. Pillow
                # clamps I;16 -> RGB and may expose 16-bit RGB PNG as RGB,
                # so check the PNG IHDR bit depth as well as decoded mode.
                if encoded[24] == 16 or source.mode in {"I", "F"} or source.mode.startswith("I;16"):
                    raise ValueError("unsupported frame PNG precision: 16-bit/float samples cannot be compared")
                for key, actual in (("width", width), ("height", height)):
                    if key in image and (type(image[key]) is not int or image[key] != actual):
                        raise ValueError("declared frame dimensions disagree with PNG")
                if getattr(source, "n_frames", 1) != 1:
                    raise ValueError("frame must be a single PNG image")
                has_alpha = "A" in source.getbands() or "transparency" in source.info
                pixels = source.convert("RGBA" if has_alpha else "RGB")
    except (Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise ValueError("frame dimensions exceed pixel limit") from exc
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise ValueError("invalid frame PNG") from exc
    extrema = ImageStat.Stat(pixels).extrema
    return pixels, {"sha256": hashlib.sha256(encoded).hexdigest(),
                    "width": width, "height": height,
                    "encoded_bytes": len(encoded),
                    "uniform": all(low == high for low, high in extrema)}


def _frame_region(region, width, height):
    if region is None:
        return {"x": 0, "y": 0, "width": width, "height": height}
    if not isinstance(region, dict) or set(region) != {"x", "y", "width", "height"}:
        raise ValueError("region requires exactly x, y, width, height")
    if any(type(value) is not int for value in region.values()):
        raise ValueError("region coordinates must be integers, not booleans")
    x, y, w, h = (region[key] for key in ("x", "y", "width", "height"))
    if x < 0 or y < 0 or w < 1 or h < 1 or x + w > width or y + h > height:
        raise ValueError("region must lie inside both original images")
    return dict(region)


def compare_frames(first_image, second_image, region=None):
    """Compare two bounded screenshots, without acquiring frames or sending input.

    Pixel changes can come from overlays, compression, noise, or animation.
    Neither changed nor identical pixels establish live video or print quality.
    Region coordinates refer to the original images; dimensions are never resized.
    """
    result = {"schema_version": 1, "comparison_status": "unknown", "outcome": "unknown",
              "first": None, "second": None, "region": None, "compared_pixels": 0,
              "changed_fraction": None, "significant_changed_fraction": None,
              "mean_abs_diff": None, "noise_tolerance_per_channel": 3,
              "live_stream_verified": False, "print_quality_verified": False,
              "warnings": ["Two screenshots do not prove a continuous/live video stream or print quality."]}
    if any(not isinstance(image, dict) or not image.get("png") for image in (first_image, second_image)):
        result["warnings"].append("A frame image is missing; no pixel comparison was possible.")
        return result
    first, result["first"] = _read_frame(first_image)
    second, result["second"] = _read_frame(second_image)
    for label in ("first", "second"):
        if result[label]["uniform"]:
            result["warnings"].append(f"The {label} frame is uniform; blank or failed capture is possible.")
    if first.size != second.size:
        result["warnings"].append("Frame dimensions differ; comparison is unknown and no resizing was performed.")
        return result
    region = _frame_region(region, *first.size)
    x, y, width, height = (region[key] for key in ("x", "y", "width", "height"))
    box = (x, y, x + width, y + height)
    mode = "RGBA" if first.mode == "RGBA" or second.mode == "RGBA" else "RGB"
    first, second = first.crop(box).convert(mode), second.crop(box).convert(mode)
    for label, pixels in (("first", first), ("second", second)):
        result[label]["region_uniform"] = all(low == high for low, high in ImageStat.Stat(pixels).extrema)
        if result[label]["region_uniform"] and not result[label]["uniform"]:
            result["warnings"].append(f"The {label} comparison region is uniform; blank or failed capture is possible.")
    difference = ImageChops.difference(first, second)
    channels = difference.split()
    maximum = channels[0]
    for channel in channels[1:]:
        maximum = ImageChops.lighter(maximum, channel)
    histogram = maximum.histogram()
    count = width * height
    changed = count - histogram[0]
    result.update(comparison_status="compared", outcome="changed_pixels" if changed else "unchanged_pixels",
                  region=region, compared_pixels=count, compared_channels=mode,
                  changed_fraction=changed / count,
                  significant_changed_fraction=sum(histogram[4:]) / count,
                  mean_abs_diff=sum(ImageStat.Stat(difference).mean) / len(channels))
    if changed and result["significant_changed_fraction"] == 0:
        result["warnings"].append("Only noise-sized channel differences were detected; motion is not established.")
    return result


def annotate_fields(image, elements):
    rectangle = image.get("screen_rect")
    if not rectangle: return image
    left, top = rectangle[:2]
    with Image.open(BytesIO(image["png"])) as source:
        marked = source.convert("RGB")
    draw = ImageDraw.Draw(marked)
    font = ImageFont.load_default(size=18)
    ids = []
    for field in elements:
        if field["type"] not in {"Edit", "ComboBox", "CheckBox"} or not field.get("visible", True): continue
        l,t,r,b = field["rect"]
        l,t,r,b = l-left,t-top,r-left,b-top
        if r <= l or b <= t or l < 0 or t < 0 or r > marked.width or b > marked.height: continue
        draw.rectangle((l,t,r,b), outline="#e000c8", width=3)
        label = "id=" + field["id"]
        text_box = draw.textbbox((l, max(0,t-22)), label, font=font)
        draw.rectangle(text_box, fill="#ffec75")
        draw.text((l,max(0,t-22)), label, fill="black", font=font)
        ids.append(field["id"])
        if len(ids) >= 30: break
    stream = BytesIO()
    marked.save(stream, "PNG")
    return {**image, "png": stream.getvalue(), "marked_element_ids": ids,
            "annotation": "MCP-only native field ID overlay; image size/coordinates unchanged; labels are not part of Bambu UI"}
