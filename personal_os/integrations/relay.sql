-- Donna's phone relay (Personal OS, ADR-098). Run once in your Supabase project's SQL editor
-- (Dashboard -> SQL Editor -> New query -> paste -> Run). Safe to run again.
--
-- Everything stored here is encrypted on your PC or phone (AES-256-GCM) with a key that never
-- leaves them: Supabase sees ciphertext and a hashed channel id, nothing else. The tables have
-- row level security on and no policies, so the API reaches them only through the functions
-- below, and each function needs the channel's token (from your pairing).

create table if not exists public.relay_snapshots (
  channel    text        not null,
  kind       text        not null check (kind ~ '^[a-z_]{1,32}$'),
  body       text        not null check (length(body) <= 400000),
  updated_at timestamptz not null default now(),
  primary key (channel, kind)
);

create table if not exists public.relay_messages (
  id         bigint generated always as identity primary key,
  channel    text        not null,
  direction  text        not null check (direction in ('to_pc', 'to_phone')),
  body       text        not null check (length(body) <= 40000),
  created_at timestamptz not null default now()
);
create index if not exists relay_messages_read on public.relay_messages (channel, direction, id);

alter table public.relay_snapshots enable row level security;
alter table public.relay_messages enable row level security;
revoke all on public.relay_snapshots, public.relay_messages from anon, authenticated;

create or replace function public.relay_channel(p_token text) returns text
language sql immutable set search_path = public as $$
  select encode(sha256(convert_to(p_token, 'UTF8')), 'hex')
$$;

-- The PC keeps one copy of each kind (status, digest, projects, ...), replaced each time.
create or replace function public.relay_put(p_token text, p_kind text, p_body text) returns void
language plpgsql security definer set search_path = public as $$
begin
  if length(p_token) < 32 then raise exception 'bad token'; end if;
  insert into relay_snapshots (channel, kind, body, updated_at)
  values (relay_channel(p_token), p_kind, p_body, now())
  on conflict (channel, kind) do update set body = excluded.body, updated_at = now();
end $$;

create or replace function public.relay_get(p_token text)
returns table (kind text, body text, updated_at timestamptz)
language sql stable security definer set search_path = public as $$
  select s.kind, s.body, s.updated_at
  from relay_snapshots s
  where s.channel = relay_channel(p_token)
$$;

-- Messages both ways: the phone's requests (to_pc) and Donna's replies (to_phone). Kept 3
-- days and at most 500 a channel.
create or replace function public.relay_send(p_token text, p_direction text, p_body text)
returns bigint
language plpgsql security definer set search_path = public as $$
declare
  ch text := relay_channel(p_token);
  new_id bigint;
begin
  if length(p_token) < 32 then raise exception 'bad token'; end if;
  delete from relay_messages m
  where m.channel = ch
    and (m.created_at < now() - interval '3 days'
         or m.id <= (select coalesce(max(x.id), 0) - 500 from relay_messages x where x.channel = ch));
  insert into relay_messages (channel, direction, body)
  values (ch, p_direction, p_body)
  returning id into new_id;
  return new_id;
end $$;

create or replace function public.relay_read(p_token text, p_direction text, p_after bigint)
returns table (id bigint, body text, created_at timestamptz)
language sql stable security definer set search_path = public as $$
  select m.id, m.body, m.created_at
  from relay_messages m
  where m.channel = relay_channel(p_token) and m.direction = p_direction and m.id > p_after
  order by m.id
  limit 50
$$;

-- Unpairing or turning the relay off deletes everything of the channel.
create or replace function public.relay_forget(p_token text) returns void
language plpgsql security definer set search_path = public as $$
begin
  delete from relay_snapshots where channel = relay_channel(p_token);
  delete from relay_messages where channel = relay_channel(p_token);
end $$;

revoke all on function public.relay_put(text, text, text), public.relay_get(text),
  public.relay_send(text, text, text), public.relay_read(text, text, bigint),
  public.relay_forget(text) from public;
grant execute on function public.relay_put(text, text, text), public.relay_get(text),
  public.relay_send(text, text, text), public.relay_read(text, text, bigint),
  public.relay_forget(text) to anon, authenticated;
