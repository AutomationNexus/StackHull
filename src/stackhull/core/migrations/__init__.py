"""SQL migrations, loaded by ``core.db`` via ``importlib.resources``.

Files are named ``NNNN_<topic>.sql`` where ``NNNN`` is the owning work package
number x 10 plus a sequence number (WP-02 owns ``0020_core.sql``; WP-08's first
migration is ``0080_<topic>.sql``). Ids form a set, not a counter: gaps are fine
and parallel WPs never collide. After WP-43, new migrations take the next id above
the highest existing one. Every WP that adds a table adds its own file and never
edits another WP's.
"""
