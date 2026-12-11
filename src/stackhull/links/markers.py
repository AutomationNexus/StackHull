"""The spellings a StackHull ownership marker in another app's state may carry.

The Homepage managed header and the Jellyfin, Audiobookshelf and autobrr API key names are display-cased
product names that also serve as exact-match ownership tests. A host adopted from the predecessor still
carries the predecessor's spelling, and a display rename will write another one, so every read accepts all
the spellings ever written while every write keeps :data:`CURRENT`.
"""

from __future__ import annotations

CURRENT = "Stackhull"  # what every marker is written with
ADOPTED = "StackHull"  # the display-cased spelling a rename adopts; recognised before it is written
PREDECESSOR = "CognitiveSystems"  # what the predecessor wrote into the same markers

# The exact allowlist every read matches against, current spelling first, then the adopted and predecessor ones.
NAMES: tuple[str, ...] = (CURRENT, ADOPTED, PREDECESSOR)
