-- Execute somente em um NOVO projeto Supabase dedicado.
begin;
create table public.finance_state (
  owner_id uuid primary key references auth.users(id) on delete cascade,
  revision bigint not null default 0 check (revision >= 0),
  payload jsonb not null check (jsonb_typeof(payload) = 'object'),
  updated_at timestamptz not null default now()
);
create table public.finance_backups (
  owner_id uuid not null references auth.users(id) on delete cascade,
  revision bigint not null,
  payload jsonb not null,
  saved_at timestamptz not null default now(),
  primary key (owner_id, revision)
);
alter table public.finance_state enable row level security;
alter table public.finance_backups enable row level security;
revoke all on public.finance_state, public.finance_backups from public, anon, authenticated;
grant select, insert, update on public.finance_state to service_role;
grant select, insert, delete on public.finance_backups to service_role;
create function public.finance_snapshot() returns trigger
language plpgsql set search_path = '' as $$
begin
  if new.owner_id <> old.owner_id or new.revision <> old.revision + 1 then
    raise exception 'Invalid revision';
  end if;
  insert into public.finance_backups(owner_id, revision, payload)
    values (old.owner_id, old.revision, old.payload);
  delete from public.finance_backups where owner_id = old.owner_id
    and revision < new.revision - 20;
  new.updated_at := now();
  return new;
end $$;
revoke all on function public.finance_snapshot() from public, anon, authenticated;
grant execute on function public.finance_snapshot() to service_role;
create trigger finance_state_backup before update on public.finance_state
for each row execute function public.finance_snapshot();
commit;
