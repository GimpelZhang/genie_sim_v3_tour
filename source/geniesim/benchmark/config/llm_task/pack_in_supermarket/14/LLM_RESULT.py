from helper import *
import numpy as np

@register()
def place_table() -> Shape:
    shape = library_call("usd", oid="benchmark_table_001", keywords=["table"])
    pos = np.array([0.0, 0.0, 0.265])
    return transform_shape(shape, translation_matrix(pos))

@register()
def place_bag() -> Shape:
    shape = library_call("usd", oid="benchmark_handbag_002", keywords=["bag", "container"])
    pos = np.array([0.2, -0.1, 0.92])
    shape = transform_shape(shape, translation_matrix(pos))
    return shape

@register()
def place_target() -> Shape:
    shape = library_call("usd", oid="benchmark_cup_105", keywords=["target", "cup"])
    pos = np.array([-0.1, 0.2, 0.86])
    shape = transform_shape(shape, translation_matrix(pos))
    return shape

@register()
def place_distractor() -> Shape:
    shape = library_call("usd", oid="benchmark_bowl_001", keywords=["distractor", "bowl"])
    pos = np.array([-0.2, -0.15, 0.86])
    shape = transform_shape(shape, translation_matrix(pos))
    return shape

@register()
def root_scene() -> Shape:
    return concat_shapes(place_table(), place_bag(), place_target(), place_distractor())