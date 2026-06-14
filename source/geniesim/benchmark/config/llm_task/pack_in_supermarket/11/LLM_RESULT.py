from helper import *
import numpy as np
import math

@register()
def place_table() -> Shape:
    shape = library_call("usd", oid="benchmark_table_002", keywords=["table"])
    pos = np.array([0.0, 0.0, 0.265])
    return transform_shape(shape, translation_matrix(pos))

@register()
def place_bag() -> Shape:
    shape = library_call("usd", oid="benchmark_handbag_003", keywords=["bag", "container"])
    pos = np.array([0.12, 0.18, 0.92])
    shape = transform_shape(shape, translation_matrix(pos))
    center = compute_shape_center(shape)
    shape = transform_shape(shape, rotation_matrix(angle=0.3, direction=(0,0,1), point=center))
    return shape

@register()
def place_target() -> Shape:
    shape = library_call("usd", oid="benchmark_orange_004", keywords=["target", "orange"])
    pos = np.array([-0.10, -0.20, 0.86])
    return transform_shape(shape, translation_matrix(pos))

@register()
def place_distractor() -> Shape:
    shape = library_call("usd", oid="benchmark_beverage_bottle_004", keywords=["distractor", "beverage_bottle"])
    pos = np.array([0.05, -0.05, 0.88])
    return transform_shape(shape, translation_matrix(pos))

@register()
def root_scene() -> Shape:
    return concat_shapes(place_table(), place_bag(), place_target(), place_distractor())