"""Version names, read one way everywhere (the update check, self-release).

"2.5.2" is a release. 3.0 adds test builds before one: "3.0.0-alpha1" (and "v3-alpha1", the tag the owner named
for the first one), "-beta2", "-rc1". A test build comes before its release: 3.0.0-alpha1 < 3.0.0-beta1 <
3.0.0-rc1 < 3.0.0, so a copy on the alpha is offered 3.0.0 when it's out, and 2.5.2 never offers the alpha.
"""
from __future__ import annotations

import re
from typing import Any, Optional, Tuple

_VERSION = re.compile(
    r"^\s*v?(\d+)(?:\.(\d+)\.(\d+))?(?:-?(alpha|beta|rc)\.?(\d+)?)?\s*$", re.I)
_STAGES = {"alpha": 0, "beta": 1, "rc": 2}
RELEASED = 3                                    # after every test stage


def parse(text: Any) -> Optional[Tuple[int, int, int, int, int]]:
    """(major, minor, patch, stage, number), or None when it isn't a version. "3-alpha1" is 3.0.0-alpha1;
    a bare "3" isn't a version."""
    m = _VERSION.match(str(text or ""))
    if not m:
        return None
    major, minor, patch, stage, number = m.groups()
    if minor is None and stage is None:
        return None
    return (int(major), int(minor or 0), int(patch or 0),
            _STAGES[stage.lower()] if stage else RELEASED, int(number or 0) if stage else 0)


def newer(a: Any, b: Any) -> bool:
    """Is version a newer than b? False when either isn't a version."""
    pa, pb = parse(a), parse(b)
    return bool(pa and pb and pa > pb)


def is_test_build(text: Any) -> bool:
    found = parse(text)
    return bool(found and found[3] != RELEASED)
