#!/usr/bin/env python3
"""Organize SVG files with practical heuristics.

This tool is focused on "pen-plotter style" SVGs where most elements are strokes
without fills. It applies lightweight, reversible heuristics:

1. Reorder contiguous drawable runs using nearest-neighbor + 2-opt refinement.
2. Optionally round numeric precision to reduce diff noise and file size.
3. Optionally remove empty <g> groups.
4. Optionally pretty-print XML output.

The algorithm is intentionally conservative: it only reorders elements that are
likely to be safe for stroke-only drawings.
"""

from __future__ import annotations

import argparse
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, List, Sequence
import xml.etree.ElementTree as ET


DRAWABLE_TAGS = {
    "path",
    "line",
    "polyline",
    "polygon",
    "rect",
    "circle",
    "ellipse",
}

CONTAINER_TAGS = {"svg", "g"}

NUMBER_RE = re.compile(r"-?(?:\d+\.\d+|\d+|\.\d+)(?:[eE][+\-]?\d+)?")


def local_name(tag: str) -> str:
    """Return XML local tag name without namespace."""
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def parse_style_attribute(style_value: str) -> dict[str, str]:
    style = {}
    for chunk in style_value.split(";"):
        if ":" not in chunk:
            continue
        key, value = chunk.split(":", 1)
        style[key.strip().lower()] = value.strip().lower()
    return style


def get_style_value(elem: ET.Element, key: str) -> str | None:
    """Read style from direct attribute or from style='a:b'."""
    if key in elem.attrib:
        return elem.attrib[key].strip().lower()
    style_attr = elem.attrib.get("style")
    if style_attr:
        return parse_style_attribute(style_attr).get(key.lower())
    return None


def is_stroke_only(elem: ET.Element) -> bool:
    """Heuristic for elements safe to reorder for plotting."""
    fill = get_style_value(elem, "fill")
    # If fill is omitted in SVG it defaults to black, so require explicit none.
    if fill not in {"none", "transparent"}:
        return False
    opacity = get_style_value(elem, "opacity")
    if opacity not in {None, "1", "1.0"}:
        return False
    if any(k in elem.attrib for k in ("filter", "mask", "clip-path")):
        return False
    return True


def _extract_numbers(value: str) -> List[float]:
    return [float(x) for x in NUMBER_RE.findall(value)]


def _average_pairs(nums: Sequence[float]) -> tuple[float, float]:
    if len(nums) < 2:
        return (0.0, 0.0)
    xs = nums[0::2]
    ys = nums[1::2]
    if not ys:
        return (sum(xs) / len(xs), 0.0)
    n = min(len(xs), len(ys))
    return (sum(xs[:n]) / n, sum(ys[:n]) / n)


def element_center(elem: ET.Element) -> tuple[float, float]:
    tag = local_name(elem.tag)
    attrib = elem.attrib
    if tag == "line":
        x1 = float(attrib.get("x1", 0.0))
        y1 = float(attrib.get("y1", 0.0))
        x2 = float(attrib.get("x2", 0.0))
        y2 = float(attrib.get("y2", 0.0))
        return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)

    if tag == "rect":
        x = float(attrib.get("x", 0.0))
        y = float(attrib.get("y", 0.0))
        w = float(attrib.get("width", 0.0))
        h = float(attrib.get("height", 0.0))
        return (x + w / 2.0, y + h / 2.0)

    if tag == "circle":
        return (float(attrib.get("cx", 0.0)), float(attrib.get("cy", 0.0)))

    if tag == "ellipse":
        return (float(attrib.get("cx", 0.0)), float(attrib.get("cy", 0.0)))

    if tag in {"polyline", "polygon"}:
        pts = attrib.get("points", "")
        nums = _extract_numbers(pts)
        return _average_pairs(nums)

    if tag == "path":
        d = attrib.get("d", "")
        nums = _extract_numbers(d)
        return _average_pairs(nums)

    return (0.0, 0.0)


def distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def build_nearest_neighbor_order(points: Sequence[tuple[float, float]]) -> List[int]:
    """Build initial route using nearest-neighbor heuristic."""
    if not points:
        return []
    remaining = set(range(len(points)))
    start = min(remaining, key=lambda i: (points[i][1], points[i][0]))
    order = [start]
    remaining.remove(start)
    while remaining:
        last = order[-1]
        next_idx = min(remaining, key=lambda i: distance(points[last], points[i]))
        order.append(next_idx)
        remaining.remove(next_idx)
    return order


def two_opt(order: List[int], points: Sequence[tuple[float, float]], max_passes: int = 3) -> List[int]:
    """Small 2-opt refinement to reduce travel distance."""
    if len(order) < 4:
        return order
    improved = True
    passes = 0
    while improved and passes < max_passes:
        improved = False
        passes += 1
        for i in range(1, len(order) - 2):
            a = order[i - 1]
            b = order[i]
            for k in range(i + 1, len(order) - 1):
                c = order[k]
                d = order[k + 1]
                current = distance(points[a], points[b]) + distance(points[c], points[d])
                swapped = distance(points[a], points[c]) + distance(points[b], points[d])
                if swapped + 1e-9 < current:
                    order[i : k + 1] = reversed(order[i : k + 1])
                    improved = True
    return order


@dataclass
class Stats:
    reordered_runs: int = 0
    reordered_elements: int = 0
    removed_empty_groups: int = 0


def reorder_run(run: Sequence[ET.Element]) -> List[ET.Element]:
    points = [element_center(e) for e in run]
    order = build_nearest_neighbor_order(points)
    order = two_opt(order, points)
    return [run[i] for i in order]


def iter_contiguous_runs(items: Sequence[ET.Element]) -> Iterator[tuple[int, int]]:
    """Yield [start, end) index ranges of reorderable runs."""
    start = None
    for idx, elem in enumerate(items):
        tag = local_name(elem.tag)
        reorderable = tag in DRAWABLE_TAGS and is_stroke_only(elem)
        if reorderable and start is None:
            start = idx
        if not reorderable and start is not None:
            yield (start, idx)
            start = None
    if start is not None:
        yield (start, len(items))


def process_container(elem: ET.Element, stats: Stats) -> None:
    children = list(elem)
    if not children:
        return

    for start, end in iter_contiguous_runs(children):
        run = children[start:end]
        if len(run) < 3:
            continue
        reordered = reorder_run(run)
        children[start:end] = reordered
        stats.reordered_runs += 1
        stats.reordered_elements += len(run)

    elem[:] = children


def remove_empty_groups(elem: ET.Element, stats: Stats) -> None:
    """Delete <g> elements with no attributes and no children."""
    for child in list(elem):
        remove_empty_groups(child, stats)
        if local_name(child.tag) == "g" and not child.attrib and len(child) == 0:
            elem.remove(child)
            stats.removed_empty_groups += 1


def round_numbers_in_text(text: str, digits: int) -> str:
    def replacer(match: re.Match[str]) -> str:
        num = float(match.group(0))
        rounded = f"{num:.{digits}f}".rstrip("0").rstrip(".")
        return rounded if rounded else "0"

    return NUMBER_RE.sub(replacer, text)


def round_numeric_attributes(elem: ET.Element, digits: int) -> None:
    for key, value in list(elem.attrib.items()):
        if any(ch.isdigit() for ch in value):
            elem.attrib[key] = round_numbers_in_text(value, digits)
    for child in elem:
        round_numeric_attributes(child, digits)


def indent_tree(elem: ET.Element, level: int = 0) -> None:
    indent = "\n" + "  " * level
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = indent + "  "
        for child in elem:
            indent_tree(child, level + 1)
        if not elem[-1].tail or not elem[-1].tail.strip():
            elem[-1].tail = indent
    elif level and (not elem.tail or not elem.tail.strip()):
        elem.tail = indent


def organize_svg(
    input_path: Path,
    output_path: Path,
    digits: int | None,
    delete_empty_groups: bool,
    pretty: bool,
) -> Stats:
    tree = ET.parse(input_path)
    root = tree.getroot()
    stats = Stats()

    for node in root.iter():
        if local_name(node.tag) in CONTAINER_TAGS:
            process_container(node, stats)

    if delete_empty_groups:
        remove_empty_groups(root, stats)

    if digits is not None:
        round_numeric_attributes(root, digits)

    if pretty:
        indent_tree(root)

    tree.write(output_path, encoding="utf-8", xml_declaration=True)
    return stats


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Organize SVG using conservative heuristic ordering."
    )
    parser.add_argument("input_svg", type=Path, help="Input SVG file path")
    parser.add_argument("output_svg", type=Path, help="Output SVG file path")
    parser.add_argument(
        "--round",
        type=int,
        default=3,
        help="Round numeric values to N decimals (default: 3, -1 disables)",
    )
    parser.add_argument(
        "--keep-empty-groups",
        action="store_true",
        help="Do not remove empty <g> groups",
    )
    parser.add_argument(
        "--no-pretty",
        action="store_true",
        help="Do not re-indent XML output",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    digits = None if args.round < 0 else args.round
    stats = organize_svg(
        input_path=args.input_svg,
        output_path=args.output_svg,
        digits=digits,
        delete_empty_groups=not args.keep_empty_groups,
        pretty=not args.no_pretty,
    )
    print(
        "Done. Reordered runs: {runs}, reordered elements: {elems}, removed empty groups: {groups}".format(
            runs=stats.reordered_runs,
            elems=stats.reordered_elements,
            groups=stats.removed_empty_groups,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
