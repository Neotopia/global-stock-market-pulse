-- Future home of the agent's user profile, in a private Neon schema.
-- NOT RUN. Apply only after the author's explicit yes (plan decision), as the
-- owner role. The read-only role gets no grant: the schema stays invisible to it.
-- Until then the MCP server uses the local JSON backend (private/agent_profile.json).

create schema if not exists private;

create table if not exists private.agent_profile (
    profile_id    text primary key default 'default',
    mode          text not null default 'guided' check (mode in ('guided', 'moderate')),
    language      text not null default 'auto',  -- 'auto' = language of the question
    display       jsonb not null default '{"decimals": 2, "percent": true}'::jsonb,
    risk_profile  text check (risk_profile in ('cautious', 'balanced', 'dynamic')),
    updated_at    timestamptz not null default now()
);

comment on table private.agent_profile is
    'Agent preferences. risk_profile only pre-selects criteria and recommended options; never used to select or rank assets.';
