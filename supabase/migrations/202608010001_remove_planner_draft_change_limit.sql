-- Planner drafts can contain every independent change found in a Crisis Card.
-- The original table migration limited `changes` to two items, which caused a
-- database CHECK violation before a three-or-more-change draft could be saved.

alter table planner_private.draft
    drop constraint if exists draft_changes_check;

alter table planner_private.draft
    add constraint draft_changes_check
    check (jsonb_typeof(changes) = 'array');

alter table planner_private.draft
    drop constraint if exists draft_check;

alter table planner_private.draft
    add constraint draft_check
    check (
        (
            status = 'READY_FOR_CONFIRMATION'
            and requires_confirmation
            and jsonb_array_length(changes) >= 1
            and jsonb_array_length(missing_fields) = 0
        )
        or (
            status = 'CONFIRMED'
            and not requires_confirmation
            and jsonb_array_length(changes) >= 1
            and jsonb_array_length(missing_fields) = 0
        )
        or (
            status in ('COLLECTING', 'NEEDS_CLARIFICATION')
            and not requires_confirmation
        )
    );
