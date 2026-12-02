"""Measure moving and missing rings against known pixel geometry."""

import pytest
from verifier.application.circles import PixelCircle, fit_ring

Image = pytest.importorskip("PIL.Image")
ImageDraw = pytest.importorskip("PIL.ImageDraw")


def test_visible_ring_measurement() -> None:
    """Recover a partially annotated blue ring and reject an absent white boundary."""
    scene = Image.new("RGB", (640, 420), (85, 75, 46))
    draw = ImageDraw.Draw(scene)
    draw.ellipse((125, 57, 465, 397), outline=(58, 147, 235), width=3)
    draw.rectangle((210, 40, 370, 63), fill=(55, 70, 63))
    circle = fit_ring(scene, PixelCircle(291, 230, 165), "blue")
    assert circle is not None
    assert (circle.x, circle.y, circle.radius) == pytest.approx(
        (295, 227, 169), abs=1.2
    )
    assert fit_ring(scene, PixelCircle(295, 227, 169), "white") is None


@pytest.mark.parametrize("exterior", [False, True])
def test_broad_boundaries_and_uniform_colour(exterior: bool) -> None:
    """Locate the centre of a wide outline or the edge of a shaded exterior.

    Args:
        exterior: Draw the unsafe region as a filled colour outside the circle.
    """
    blue, land = (54, 137, 232), (89, 85, 55)
    scene = Image.new("RGB", (480, 360), blue if exterior else land)
    seed = PixelCircle(230, 160, 115)
    assert fit_ring(scene, seed, "blue") is None
    draw = ImageDraw.Draw(scene)
    box = (100, 50, 360, 310)
    if exterior:
        draw.ellipse(box, fill=land)
    else:
        draw.ellipse(box, outline=blue, width=17)
    result = fit_ring(scene, seed, "blue")
    assert result is not None
    assert (result.x, result.y, result.radius) == pytest.approx(
        (230, 180, 130 if exterior else 122), abs=1.5
    )


def test_scale_comes_from_the_drawn_line() -> None:
    """An approximate 113-pixel guess resolves to the actual 81-pixel ruler or an absent reading."""
    from verifier.application.circles import ruler_length

    picture = Image.new("RGB", (500, 180), (31, 51, 55))
    box = (117, 83, 157, 101)
    assert ruler_length(picture, box, 113) is None
    ImageDraw.Draw(picture).line((115, 120, 195, 120), width=3, fill="white")
    assert ruler_length(picture, box, 113) == 81


def test_segmented_and_colour_scales_use_the_full_distance() -> None:
    """Measure a labelled span on a two-tone bar and a blue bar beside its label."""
    from verifier.application.circles import ruler_length

    image = Image.new("RGB", (340, 140), (91, 112, 124))
    draw = ImageDraw.Draw(image)
    draw.rectangle((102, 68, 151, 74), fill="black")
    draw.rectangle((152, 68, 201, 74), fill="white")
    assert ruler_length(image, (100, 43, 153, 59), 100) == 100
    draw.rectangle((102, 68, 201, 74), fill=(3, 125, 237))
    assert ruler_length(image, (214, 62, 258, 81), 100) == 100


def test_distance_labels_can_wrap_the_scale_or_mark_grid_ticks() -> None:
    """Recover a vertical annotation and a pair of labelled grid coordinates from native pixels."""
    from verifier.application.desktop import TextLine
    from verifier.application.map_measurement import measured_scale

    image = Image.new("RGB", (360, 180), (91, 112, 124))
    draw = ImageDraw.Draw(image)
    draw.rectangle((120, 31, 125, 130), fill=(244, 197, 31))
    label = TextLine("Scale 0.1 km per division", 137, 32, 270, 47)
    assert measured_scale(image, (label,), 100, 94) == 100
    blank = Image.new("RGB", image.size, (91, 112, 124))
    ticks = (TextLine("100 m", 60, 8, 100, 24), TextLine("200 m", 160, 8, 200, 24))
    assert measured_scale(blank, ticks, 100, 94) == 100


def test_registered_destination_preserves_direction_after_map_rotation() -> None:
    """Match a prior destination on a rotated, zoomed and translated second screen."""
    from verifier.application.map_registration import register_maps

    landmarks = {"farm": 120 + 170j, "depot": 290 + 165j, "ridge": 210 + 260j}
    other = {name: (1.2j * point) + (700 + 18j) for name, point in landmarks.items()}
    transform = register_maps(landmarks, other)
    earlier = PixelCircle(235, 181, 93)
    projected = transform.circle(earlier)
    assert (projected.x, projected.y, projected.radius) == pytest.approx(
        (482.8, 300, 111.6)
    )
    opposite = transform.circle(PixelCircle(165, 181, 93))
    assert abs(opposite.y - projected.y) > 80
    with pytest.raises(ValueError):
        register_maps(landmarks, {**other, "ridge": other["ridge"] + 80j})
