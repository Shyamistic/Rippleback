-- The witness's database role: it can read events and nothing else.
-- psql -U rippleback -d rippleback -v pw="$RB_WITNESS_PG_PASSWORD" -f create_role.sql
SELECT 'CREATE ROLE rb_witness LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rb_witness')
\gexec
ALTER ROLE rb_witness PASSWORD :'pw';
GRANT USAGE ON SCHEMA public TO rb_witness;
GRANT SELECT ON public.events TO rb_witness;
