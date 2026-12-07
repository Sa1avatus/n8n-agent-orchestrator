-- AHAWR Board — Postgres role for the board (least privilege)
--
-- The board needs only reads plus writes on its own schema (board.*),
-- plus SELECT/UPDATE/INSERT on the four n8n mission data tables.  Those
-- tables live in the public schema under their physical
-- data_table_user_* names (see ahawr-runner/docs/board-data-model.md).
--
-- The role is a LOGIN role so the dashboard can connect as board_operator.
-- Its password is a placeholder (CHANGE_ME); the operator replaces it with
-- the real password at deploy time, e.g.:
--     ALTER ROLE board_operator PASSWORD '<real-password>';
--
-- No GRANT on public.missions / public."Live State" / public."Event log" /
-- public.hermes_config beyond SELECT/UPDATE/INSERT; no DDL, no other
-- objects, no superuser.

-- Idempotent role creation: skip if the role already exists.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'board_operator') THEN
        CREATE ROLE board_operator LOGIN PASSWORD 'CHANGE_ME';
    END IF;
END
$$;

-- Board tables: full DML (SELECT/INSERT/UPDATE/DELETE).
GRANT USAGE ON SCHEMA board TO board_operator;
GRANT SELECT, INSERT, UPDATE, DELETE ON
    board.templates,
    board.queue,
    board.mission_config,
    board.task_overrides,
    board.changelog,
    board.flags,
    board.preflight,
    board.project_rules,
    board.i18n_languages,
    board.i18n_strings
    TO board_operator;

GRANT USAGE ON SEQUENCE board.changelog_id_seq TO board_operator;

-- n8n mission data tables: every install has its own ids, so they are found by name.
-- Run this file again after creating the tables when it reports fewer than four.
DO $$
DECLARE
    found record;
    granted int := 0;
BEGIN
    FOR found IN
        SELECT 'data_table_user_' || id AS physical FROM public.data_table
        WHERE name IN ('missions', 'Autonomous Agent Task State',
                       'Autonomous Agent Task Attempts', 'hermes_config', 'hermes config')
    LOOP
        EXECUTE format('GRANT SELECT, INSERT, UPDATE ON public.%I TO board_operator',
                       found.physical);
        EXECUTE format('GRANT USAGE, SELECT ON SEQUENCE public.%I TO board_operator',
                       found.physical || '_id_seq');
        granted := granted + 1;
    END LOOP;
    IF granted < 4 THEN
        RAISE WARNING 'only % of the 4 mission data tables exist', granted;
    END IF;
END
$$;
