from helper import *
import numpy as np

"""
scene_name: real2sim_custom_room
description: Real-to-sim scene with reconstructed room background and dynamic objects on table.
Uses invisible proxy colliders for floor and table physics.
Coordinate system: +x forward, +y left, +z up, ground at z=0.0
"""

TABLE_HEIGHT = 0.71  # Table top height in meters (from README.md)

# Dynamic objects with real-world dimensions
OBJECTS = [
    {"oid": "benchmark_cup_000", "name": "cup", "height": 0.10, "x": 0.0, "y": 0.1},
    {"oid": "benchmark_bag_000", "name": "bag", "height": 0.06, "x": 0.1, "y": -0.1},
    {"oid": "benchmark_can_000", "name": "can", "height": 0.12, "x": -0.1, "y": 0.0},
]


@register()
def invisible_floor() -> Shape:
    """Invisible ground plane at z=0 for robot and object support."""
    return primitive_call(
        'cube',
        shape_kwargs={'scale': (100.0, 100.0, 0.001)},
        info={'name': 'floor_collision', 'type': 'collision_proxy'},
        color=(0.5, 0.5, 0.5)
    )


@register()
def invisible_table_proxy() -> Shape:
    """
    Invisible table surface proxy at z=0.71m.
    This provides collision support for objects on the table.
    The 3DGS rendering shows the visual table; this is physics only.
    """
    table_size = (1.2, 0.8, 0.02)
    table = primitive_call(
        'cube',
        shape_kwargs={'scale': table_size},
        info={'name': 'table_collision', 'type': 'collision_proxy'},
        color=(0.7, 0.7, 0.7)
    )
    # Position: center of cube at z = TABLE_HEIGHT - thickness/2 = 0.71 - 0.01 = 0.70
    # So top surface is at z = 0.70 + 0.01 = 0.71
    table_center_z = TABLE_HEIGHT - table_size[2] / 2.0
    return transform_shape(table, translation_matrix([0.0, 0.0, table_center_z]))


@register()
def real2sim_object(oid: str, name: str, x: float, y: float, z: float) -> Shape:
    """Place a real2sim object at the given position."""
    keywords = [name, "real2sim", "on_table", "graspable"]
    obj = library_call("usd", oid=oid, keywords=keywords)
    obj = transform_shape(obj, translation_matrix([x, y, z]))
    obj_center = compute_shape_center(obj)
    obj = transform_shape(
        obj,
        rotation_matrix(np.random.uniform(0, 2 * math.pi), direction=(0, 0, 1), point=obj_center)
    )
    return obj


@register()
def real2sim_objects_on_table() -> Shape:
    """Place all dynamic objects on the table surface."""
    shapes = []
    for obj_info in OBJECTS:
        # Object bottom sits on table top (z=TABLE_HEIGHT)
        # library_call("usd") origin is at object bottom, so z = TABLE_HEIGHT
        obj = real2sim_object(
            oid=obj_info["oid"],
            name=obj_info["name"],
            x=obj_info["x"],
            y=obj_info["y"],
            z=TABLE_HEIGHT,
        )
        shapes.append(obj)
    return concat_shapes(*shapes)


@register()
def real2sim_room() -> Shape:
    """Load the reconstructed room background (visual-only, 3DGS point cloud)."""
    return library_call("usd", oid="room_background", keywords=["room", "real2sim", "background", "visual_only"])


@register()
def root_scene() -> Shape:
    """
    Assemble the complete real2sim scene:
    1. Visual background (3DGS point cloud - no physics)
    2. Invisible floor collision (z=0)
    3. Invisible table collision (z=0.71m)
    4. Dynamic objects on table (with collision, placed at z=TABLE_HEIGHT)
    """
    room = real2sim_room()
    floor = invisible_floor()
    table = invisible_table_proxy()
    objects = real2sim_objects_on_table()

    return concat_shapes(room, floor, table, objects)
