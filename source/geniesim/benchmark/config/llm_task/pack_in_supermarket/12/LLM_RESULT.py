from helper import *
import numpy as np
import math

@register()
def place_bag() -> Shape:
    shape = library_call("usd", oid="benchmark_handbag_000", keywords=["bag", "container"])
    pos = np.array([-0.18, 0.20, 0.92])
    shape = transform_shape(shape, translation_matrix(pos))
    center = compute_shape_center(shape)
    shape = transform_shape(shape, rotation_matrix(angle=0.0, direction=(0,0,1), point=center))
    return shape

@register()
def place_target() -> Shape:
    shape = library_call("usd", oid="benchmark_beverage_bottle_001", keywords=["target", "Coca-Cola can"])
    pos = np.array([0.20, -0.18, 0.88])
    shape = transform_shape(shape, translation_matrix(pos))
    return shape

@register()
def place_distractor1() -> Shape:
    shape = library_call("usd", oid="benchmark_apple_001", keywords=["distractor", "apple"])
    pos = np.array([0.05, 0.10, 0.86])
    shape = transform_shape(shape, translation_matrix(pos))
    return shape

@register()
def place_distractor2() -> Shape:
    shape = library_call("usd", oid="benchmark_green_apple_001", keywords=["distractor", "green_apple"])
    pos = np.array([-0.05, -0.10, 0.86])
    shape = transform_shape(shape, translation_matrix(pos))
    return shape

@register()
def place_table() -> Shape:
    shape = library_call("usd", oid="benchmark_table_006", keywords=["table"])
    pos = np.array([0.0, 0.0, 0.265])
    return transform_shape(shape, translation_matrix(pos))

@register()
def root_scene() -> Shape:
    return concat_shapes(place_table(), place_bag(), place_target(), place_distractor1(), place_distractor2())