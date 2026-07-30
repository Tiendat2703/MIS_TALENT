begin;

alter table public.context
    add column if not exists "FinanceChange" text;

comment on column public.context."FinanceChange" is
    'JSON text history of immutable Finance Crisis scenarios. Original inputs remain in finance_pack.baseline_inputs.';

commit;
