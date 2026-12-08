"""The migration steps; importing this package registers steps 0-11 in ``apply.STEPS``.

Part c adds steps 6 and 7b-10 after step 5; later parts add theirs with ``apply.register_step`` and need no driver change. The data-root
ownership pass (7a) runs before step 5 so it finishes while v1 still runs as root; the per-app 7a
passes run inside step 5.
"""

from stackhull.migrate.apply import register_step
from stackhull.migrate.steps import (
    s00_preconditions,
    s01_freeze,
    s02_network,
    s03_secrets,
    s04_certs,
    s05_cutover,
    s06_edge,
    s07a_ownership,
    s07b_ownership,
    s08_links,
    s09_subnet_settings,
    s10_removals,
    s11_verify,
)

_ORDER = (
    s00_preconditions, s01_freeze, s02_network, s03_secrets, s04_certs, s07a_ownership, s05_cutover,
    s06_edge, s07b_ownership, s08_links, s09_subnet_settings, s10_removals,
    s11_verify,
)  # fmt: skip
for _mod in _ORDER:
    register_step(_mod.STEP)
