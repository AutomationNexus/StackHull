-- WP-261g (Phase STACKS): the install plan remembers which of its apps the operator acknowledged the risk of
-- (`exposure_default.exposure_risks`), so a retry or a skip re-submits the job with the same acknowledgement and the
-- job can enforce it (SEC-W1b LOW-1). Additive only: one new column; a plan stored before this release has none
-- acknowledged, and a retry of its risky app is asked again (the operator starts the plan over).
--   acknowledged: 1 when the app's id was in the start request's `acknowledge` list, else 0.
ALTER TABLE setup_install_plan ADD COLUMN acknowledged INTEGER NOT NULL DEFAULT 0;
