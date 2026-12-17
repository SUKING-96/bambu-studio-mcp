from io import BytesIO
from PIL import Image
from bambu_mcp.visual import annotate_fields


def test_field_overlay_uses_client_origin_and_keeps_original_pixels_unchanged():
    stream = BytesIO()
    Image.new("RGB", (100, 100), "white").save(stream, "PNG")
    original = stream.getvalue()
    image = {"png": original, "width": 100, "height": 100, "screen_rect": [10, 20, 110, 120]}
    elements = [{"id": "7", "type": "Edit", "visible": True, "rect": [30, 40, 60, 70]}]
    marked = annotate_fields(image, elements)
    assert marked["marked_element_ids"] == ["7"]
    assert marked["width"] == 100 and marked["height"] == 100
    with Image.open(BytesIO(marked["png"])) as result:
        assert result.getpixel((20, 20)) != (255, 255, 255)
        assert result.getpixel((5, 5)) == (255, 255, 255)
    assert image["png"] == original
