"""Shared geometry and visual rules for entry, related-word and definition dragging."""
ANIMATION_MS = 150


def move_layout_item(layout, items, source, target):
    """Move one existing input group, without temporarily emptying its layout."""
    item = items.pop(source)
    items.insert(target, item)
    layout.removeWidget(item)
    layout.insertWidget(target, item)


def drag_target(groups, source, current, top, base=0, *, inside=True, pointer_y=None):
    """Keep the last preview target outside this drag's viewport or owner scope."""
    if not inside or (pointer_y is not None and
                      not in_drag_scope(groups, base, pointer_y)):
        return current
    return insertion_index(groups, source, top, base)


def in_drag_scope(groups, base, pointer_y):
    return base <= pointer_y < base + sum(group[3] for group in groups)


def insertion_index(groups, source, top, base=0):
    target, offset = 0, base
    for i, group in enumerate(groups):
        if i == source:
            continue
        if top < offset + group[3] / 2:
            break
        target += 1
        offset += group[3]
    return target


def group_positions(groups, base=0):
    positions = {}
    for key, start, end, height in groups:
        positions[key] = float(base)
        base += height
    return positions


def edge_scroll_delta(y, height):
    """Pixels per 16 ms tick: gentle near the edge, faster farther outside."""
    edge = min(32, height / 2)
    depth = edge - y if y < edge else y - height + edge
    if depth <= 0:
        return 0
    speed = min(20, 1 + int(depth / 16))
    return -speed if y < edge else speed


def drag_scroll_delta(y, height, position, minimum, maximum, base, scope_height):
    """Scroll outside the viewport too, without leaving the sortable owner."""
    delta = edge_scroll_delta(y, height)
    if delta < 0:
        return -min(-delta, max(0, position - max(minimum, base)))
    return min(delta, max(0, min(maximum, base + scope_height - height) - position))


def projected_drag_point(x, y, width, height):
    return max(0, min(x, width - 1)), max(0, min(y, height - 1))
