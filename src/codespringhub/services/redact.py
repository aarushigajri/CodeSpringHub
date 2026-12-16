"""Swap file paths for short labels before anything reaches Claude or a log (spec cards E5).

    /home/jdoe/csl_results/rnaseq/exp1/counts/x.txt  ->  <results>/counts/x.txt
    /grid/lab/jdoe/run7/A_R1.fastq.gz                 ->  ds:jdoe/run7/A_R1.fastq.gz
    /grid/.../pipelines/releases/v1.1.9/steps/star.sh ->  <csp>/steps/star.sh
    /home/jdoe/other/file.txt                         ->  ~/other/file.txt
    any other absolute path                           ->  <path>/file.txt   (the file name only)

Longer (more specific) roots win. Text that is not a path is left alone.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

# An absolute path: "/" then a segment starting with a letter, "_" or ".", stopping at spaces,
# quotes and brackets ("3/4" and "50%/60%" are not paths).
_ABS_PATH = re.compile(r"(?<![\w.:/~<>%-])/(?=[A-Za-z_.])(?:[^\s'\"<>()\[\]{},;:|`]+/?)+")


class Masker:
    def __init__(self, roots: Iterable[tuple[str, str]] = ()) -> None:
        """roots: (absolute path, label) pairs. A trailing "/" on a path is ignored."""
        pairs = [(p.rstrip("/"), label) for p, label in roots if p and p.rstrip("/")]
        self.roots = sorted(pairs, key=lambda pl: -len(pl[0]))

    def add(self, path: str, label: str) -> None:
        self.roots.append((path.rstrip("/"), label))
        self.roots.sort(key=lambda pl: -len(pl[0]))

    def path(self, value: str) -> str:
        """One path, as a label."""
        for root, label in self.roots:
            if value == root:
                return label
            if value.startswith(root + "/"):
                return label + value[len(root) :]
        name = value.rstrip("/").rsplit("/", 1)[-1]
        return f"<path>/{name}" if name else "<path>"

    def text(self, value: str) -> str:
        """Every path inside a piece of text."""
        for root, label in self.roots:
            value = re.sub(re.escape(root) + r"(?=/|$|[^\w.-])", label.replace("\\", "\\\\"), value)
        return _ABS_PATH.sub(lambda m: self.path(m.group(0)), value)

    def any(self, value: Any) -> Any:
        """Every string inside a JSON-like value."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.any(v) for v in value]
        if isinstance(value, tuple):
            return tuple(self.any(v) for v in value)
        if isinstance(value, dict):
            return {k: self.any(v) for k, v in value.items()}
        return value
