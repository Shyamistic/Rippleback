-- Rippleback W01 ledger schema.
-- Apply as the database owner. The gateway role receives no read or mutation privilege.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rippleback_gateway') THEN
        CREATE ROLE rippleback_gateway NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'gateway') THEN
        CREATE ROLE gateway NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rippleback_admin') THEN
        CREATE ROLE rippleback_admin NOLOGIN;
    END IF;
END
$$;

CREATE TABLE IF NOT EXISTS public.events (
    seq BIGINT PRIMARY KEY,
    ts TEXT NOT NULL,
    agent_id TEXT,
    task_id TEXT,
    kind TEXT NOT NULL CHECK (kind IN (
        'task_start', 'task_end', 'tool_call', 'tool_result', 'read', 'predicate_read',
        'write', 'msg_send', 'msg_deliver', 'effect_submit', 'effect_release',
        'effect_compensate', 'spawn', 'alert', 'fence', 'repair_step', 'bypass_attempt',
        'config_change', 'approval'
    )),
    epoch INTEGER NOT NULL DEFAULT 0 CHECK (epoch >= 0),
    payload JSONB NOT NULL,
    payload_hash TEXT NOT NULL CHECK (payload_hash ~ '^[0-9a-f]{64}$'),
    payload_ref TEXT,
    prev_hash TEXT NOT NULL CHECK (prev_hash ~ '^[0-9a-f]{64}$'),
    hash TEXT NOT NULL UNIQUE CHECK (hash ~ '^[0-9a-f]{64}$')
);

CREATE INDEX IF NOT EXISTS events_kind_seq_idx ON public.events (kind, seq);
CREATE INDEX IF NOT EXISTS events_task_seq_idx ON public.events (task_id, seq);

CREATE TABLE IF NOT EXISTS public.versions (
    version_id TEXT PRIMARY KEY,
    record_key TEXT NOT NULL,
    seq_no BIGINT NOT NULL REFERENCES public.events (seq),
    value_json JSONB,
    value_hash TEXT NOT NULL CHECK (value_hash ~ '^[0-9a-f]{64}$'),
    prev_version_id TEXT,
    writer_event BIGINT NOT NULL REFERENCES public.events (seq),
    status TEXT NOT NULL CHECK (status IN ('live', 'superseded', 'fenced', 'reverted', 'rederived')),
    rederived_from TEXT,
    epoch INTEGER NOT NULL DEFAULT 0 CHECK (epoch >= 0)
);
CREATE INDEX IF NOT EXISTS versions_record_seq_idx ON public.versions (record_key, seq_no);
CREATE INDEX IF NOT EXISTS versions_writer_event_idx ON public.versions (writer_event);

CREATE TABLE IF NOT EXISTS public.reads (
    event_seq BIGINT NOT NULL REFERENCES public.events (seq),
    version_id TEXT NOT NULL,
    PRIMARY KEY (event_seq, version_id)
);
CREATE INDEX IF NOT EXISTS reads_version_event_idx ON public.reads (version_id, event_seq);

CREATE TABLE IF NOT EXISTS public.predicate_reads (
    event_seq BIGINT PRIMARY KEY REFERENCES public.events (seq),
    "table" TEXT NOT NULL,
    predicate_json JSONB NOT NULL,
    mutable_fields TEXT[] NOT NULL DEFAULT '{}',
    result_versions TEXT[] NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS predicate_reads_table_seq_idx
    ON public.predicate_reads ("table", event_seq);

CREATE TABLE IF NOT EXISTS public.tasks (
    task_id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    role TEXT NOT NULL,
    parent_msg_id TEXT,
    config_version TEXT NOT NULL,
    context_id TEXT NOT NULL,
    started_seq BIGINT NOT NULL REFERENCES public.events (seq),
    ended_seq BIGINT REFERENCES public.events (seq),
    status TEXT,
    redo_of TEXT,
    repair_epoch INTEGER NOT NULL DEFAULT 0 CHECK (repair_epoch >= 0)
);
CREATE INDEX IF NOT EXISTS tasks_agent_started_idx ON public.tasks (agent_id, started_seq);

CREATE TABLE IF NOT EXISTS public.messages (
    msg_id TEXT PRIMARY KEY,
    from_task TEXT NOT NULL,
    to_agent TEXT NOT NULL,
    payload_hash TEXT NOT NULL CHECK (payload_hash ~ '^[0-9a-f]{64}$'),
    sent_seq BIGINT NOT NULL REFERENCES public.events (seq),
    delivered_seq BIGINT REFERENCES public.events (seq),
    protocol TEXT NOT NULL CHECK (protocol IN ('mcp_msg', 'a2a'))
);
CREATE INDEX IF NOT EXISTS messages_delivery_idx ON public.messages (to_agent, delivered_seq);

CREATE TABLE IF NOT EXISTS public.effects (
    effect_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    "class" TEXT NOT NULL CHECK ("class" IN ('none', 'idempotent', 'reversible', 'compensable', 'irreversible')),
    kind TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    args_hash TEXT NOT NULL CHECK (args_hash ~ '^[0-9a-f]{64}$'),
    state TEXT NOT NULL CHECK (state IN ('held', 'released', 'executed', 'cancelled', 'compensated', 'open')),
    hold_until TEXT,
    released_seq BIGINT REFERENCES public.events (seq),
    compensation_of TEXT,
    bank_ref TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS effects_idempotency_key_idx ON public.effects (idempotency_key);

CREATE TABLE IF NOT EXISTS public.documents (
    doc_hash TEXT PRIMARY KEY CHECK (doc_hash ~ '^[0-9a-f]{64}$'),
    source TEXT NOT NULL,
    content_ref TEXT NOT NULL,
    scanner_flags JSONB NOT NULL DEFAULT '[]'::jsonb
);

CREATE TABLE IF NOT EXISTS public.agent_configs (
    config_version TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    prompt_hash TEXT NOT NULL CHECK (prompt_hash ~ '^[0-9a-f]{64}$'),
    model_id TEXT NOT NULL,
    temperature DOUBLE PRECISION NOT NULL DEFAULT 0,
    tools_hash TEXT NOT NULL CHECK (tools_hash ~ '^[0-9a-f]{64}$')
);

CREATE TABLE IF NOT EXISTS public.incidents (
    incident_id TEXT PRIMARY KEY,
    roots TEXT[] NOT NULL DEFAULT '{}',
    onset_seq BIGINT REFERENCES public.events (seq),
    identified_seq BIGINT REFERENCES public.events (seq),
    fenced_seq BIGINT REFERENCES public.events (seq),
    repaired_seq BIGINT REFERENCES public.events (seq),
    verified_seq BIGINT REFERENCES public.events (seq),
    receipt_hash TEXT CHECK (receipt_hash IS NULL OR receipt_hash ~ '^[0-9a-f]{64}$')
);

CREATE OR REPLACE FUNCTION public.ledger_head()
RETURNS TABLE (seq BIGINT, hash TEXT)
LANGUAGE sql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT e.seq, e.hash
    FROM public.events AS e
    ORDER BY e.seq DESC
    LIMIT 1
$$;

CREATE OR REPLACE FUNCTION public.append_event(
    p_seq BIGINT,
    p_ts TEXT,
    p_agent_id TEXT,
    p_task_id TEXT,
    p_kind TEXT,
    p_epoch INTEGER,
    p_payload JSONB,
    p_payload_hash TEXT,
    p_payload_ref TEXT,
    p_prev_hash TEXT,
    p_hash TEXT
)
RETURNS TABLE (seq BIGINT, hash TEXT)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    current_seq BIGINT;
    current_hash TEXT;
BEGIN
    PERFORM pg_advisory_xact_lock(834736218);
    SELECT e.seq, e.hash
    INTO current_seq, current_hash
    FROM public.events AS e
    ORDER BY e.seq DESC
    LIMIT 1;

    IF p_seq IS DISTINCT FROM COALESCE(current_seq, 0) + 1 THEN
        RAISE EXCEPTION 'event sequence is not contiguous: expected %, got %',
            COALESCE(current_seq, 0) + 1, p_seq
            USING ERRCODE = 'serialization_failure';
    END IF;
    IF p_prev_hash IS DISTINCT FROM COALESCE(current_hash, repeat('0', 64)) THEN
        RAISE EXCEPTION 'event predecessor does not match the current ledger head'
            USING ERRCODE = 'serialization_failure';
    END IF;

    RETURN QUERY
    INSERT INTO public.events (
        seq, ts, agent_id, task_id, kind, epoch, payload, payload_hash, payload_ref, prev_hash, hash
    )
    VALUES (
        p_seq, p_ts, p_agent_id, p_task_id, p_kind, p_epoch, p_payload,
        p_payload_hash, p_payload_ref, p_prev_hash, p_hash
    )
    RETURNING public.events.seq, public.events.hash;
END
$$;

CREATE OR REPLACE FUNCTION public.reject_gateway_event_mutation()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF current_user IN ('rippleback_gateway', 'gateway') THEN
        RAISE EXCEPTION 'events is append-only for the gateway role'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- The admin role is deliberately allowed to make a forensic edit. ledger verify must detect it.
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END
$$;

DROP TRIGGER IF EXISTS events_no_update_delete ON public.events;
CREATE TRIGGER events_no_update_delete
    BEFORE UPDATE OR DELETE ON public.events
    FOR EACH ROW EXECUTE FUNCTION public.reject_gateway_event_mutation();

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM rippleback_gateway, gateway;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC, rippleback_gateway, gateway;
GRANT USAGE ON SCHEMA public TO rippleback_gateway, gateway;
GRANT INSERT ON public.events TO rippleback_gateway, gateway;
GRANT EXECUTE ON FUNCTION public.ledger_head() TO rippleback_gateway, gateway;
GRANT EXECUTE ON FUNCTION public.append_event(
    BIGINT, TEXT, TEXT, TEXT, TEXT, INTEGER, JSONB, TEXT, TEXT, TEXT, TEXT
) TO rippleback_gateway, gateway;

GRANT USAGE ON SCHEMA public TO rippleback_admin;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO rippleback_admin;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO rippleback_admin;

ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM PUBLIC;
