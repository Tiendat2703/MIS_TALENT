create schema if not exists planner_private;

revoke all on schema planner_private from public, anon, authenticated, service_role;
grant usage on schema planner_private to postgres;

create table planner_private.draft (
    draft_id text primary key
        check (draft_id ~ '^crisis-[0-9a-f]{32}$'),
    contract_id varchar not null
        references public.contract (contract_id)
        on update cascade
        on delete restrict,
    status text not null
        check (
            status in (
                'COLLECTING',
                'NEEDS_CLARIFICATION',
                'READY_FOR_CONFIRMATION',
                'CONFIRMED'
            )
        ),
    assistant_message text not null
        check (char_length(assistant_message) between 1 and 500),
    changes jsonb not null default '[]'::jsonb
        check (
            jsonb_typeof(changes) = 'array'
            and jsonb_array_length(changes) <= 2
        ),
    missing_fields jsonb not null default '[]'::jsonb
        check (jsonb_typeof(missing_fields) = 'array'),
    requires_confirmation boolean not null default false,
    baseline jsonb not null
        check (jsonb_typeof(baseline) = 'object'),
    version bigint not null default 0
        check (version >= 0),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    check (
        (
            status = 'READY_FOR_CONFIRMATION'
            and requires_confirmation
            and jsonb_array_length(changes) between 1 and 2
            and jsonb_array_length(missing_fields) = 0
        )
        or (
            status = 'CONFIRMED'
            and not requires_confirmation
            and jsonb_array_length(changes) between 1 and 2
            and jsonb_array_length(missing_fields) = 0
        )
        or (
            status in ('COLLECTING', 'NEEDS_CLARIFICATION')
            and not requires_confirmation
        )
    )
);

create table planner_private.message (
    message_id bigint generated always as identity primary key,
    draft_id text not null
        references planner_private.draft (draft_id)
        on delete cascade,
    item jsonb not null
        check (jsonb_typeof(item) = 'object'),
    created_at timestamptz not null default now()
);

create index planner_message_draft_latest_idx
    on planner_private.message (draft_id, message_id desc);

alter table planner_private.draft enable row level security;
alter table planner_private.message enable row level security;

revoke all on all tables in schema planner_private
    from public, anon, authenticated, service_role;
revoke all on all sequences in schema planner_private
    from public, anon, authenticated, service_role;

grant select, insert, update, delete
    on planner_private.draft, planner_private.message
    to postgres;
grant usage, select
    on all sequences in schema planner_private
    to postgres;

comment on schema planner_private is
    'Backend-only storage for Crisis Planner drafts and Agents SDK session memory.';
comment on table planner_private.draft is
    'Canonical Crisis Planner state. Confirming a draft does not run the analysis pipeline.';
comment on table planner_private.message is
    'Ordered Agents SDK input items for one Crisis Planner draft.';
