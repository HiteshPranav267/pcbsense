import itertools
import math

import pytest
from shapely.geometry import Point, box

from pcbsense.geometry import (
    arc_points,
    outline_from_paths,
    pad_shape,
    polygon_from_ring,
    rotate,
    signed_area,
)


def test_rotation_is_counter_clockwise_on_screen():
    # Y points down, so turning "right" by +90 degrees must point up, which is -Y.
    assert rotate(1, 0, 90) == pytest.approx((0, -1))


def test_quarter_arc_length_and_radius():
    points = arc_points((10, 0), (10 * math.cos(math.pi / 4), 10 * math.sin(math.pi / 4)), (0, 10))
    length = sum(math.dist(a, b) for a, b in itertools.pairwise(points))
    assert length == pytest.approx(10 * math.pi / 2, rel=1e-3)
    assert all(math.hypot(x, y) == pytest.approx(10) for x, y in points)


def test_arc_goes_the_long_way_when_the_mid_point_is_there():
    s = 10 * math.sqrt(0.5)
    points = arc_points((10, 0), (-s, -s), (0, 10))
    length = sum(math.dist(a, b) for a, b in itertools.pairwise(points))
    assert length == pytest.approx(10 * math.pi * 1.5, rel=1e-3)


def test_arc_through_points_on_a_line():
    assert arc_points((0, 0), (1, 0), (2, 0)) == [(0, 0), (1, 0), (2, 0)]


def test_slits_become_holes():
    # A 10 x 10 square with a 2 x 2 hole, joined by a zero-width slit from (0, 0).
    ring = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0), (4, 4), (4, 6), (6, 6), (6, 4), (4, 4)]
    shape = polygon_from_ring(ring)
    assert abs(signed_area(ring)) == pytest.approx(96)
    assert shape.area == pytest.approx(96)
    assert not shape.contains(Point(5, 5))


def test_pad_shapes():
    assert pad_shape((0, 0), (2, 1), "rect", 0).area == pytest.approx(2)
    # Turned by 90 degrees, a 2 x 1 pad is 1 wide and 2 tall.
    assert pad_shape((0, 0), (2, 1), "rect", 90).bounds == pytest.approx((-0.5, -1, 0.5, 1))
    assert pad_shape((0, 0), (2, 1), "oval", 90).bounds == pytest.approx((-0.5, -1, 0.5, 1))


def test_outline_with_a_cut_out_and_sloppy_corners():
    outer = [[(0, 0), (20, 0)], [(20.001, 0), (20, 10)], [(20, 10), (0, 10)], [(0, 10), (0, 0.002)]]
    inner = [list(box(5, 4, 7, 6).exterior.coords)]
    assert outline_from_paths(outer + inner).area == pytest.approx(200 - 4, abs=0.05)


def test_open_outline():
    assert outline_from_paths([[(0, 0), (20, 0)], [(20, 0), (20, 10)]]) is None
    assert outline_from_paths([]) is None
