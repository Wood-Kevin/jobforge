-- 0013_item_matching_switch: an experience item the person keeps in their profile but that job matching never uses
-- (2026-11-05; Kevin, on the Army role being cited as IT experience: "army had really nothing to do with IT and it was
-- almost 20 years ago", "Still need to keep it for veteran and such related questions"). An item switched off is left
-- out of every profile snapshot (evaluation/snapshot.py), so the model never reads it, match_citations cannot name it
-- (FK to the snapshot's items) and E4 never counts its dates toward years. Eligibility facts are always used: code
-- checks them, and leaving one out would turn its answers into questions.
-- Rejected: deleting the item (it stays the person's record); a years-only flag (the model also used the role as a
-- bridge, 117 matches on the jobs assessed then).
ALTER TABLE experience_items ADD COLUMN use_for_matching INTEGER NOT NULL DEFAULT 1
    CHECK (use_for_matching IN (0, 1) AND (use_for_matching = 1 OR kind <> 'eligibility'));
