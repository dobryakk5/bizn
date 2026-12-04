-- Apply after leadscanner Alembic upgrade, as DBA. Role faktops must exist.
GRANT CONNECT ON DATABASE leadscanner TO faktops;
GRANT USAGE ON SCHEMA public TO faktops;
GRANT INSERT (company_name,cohort,lead_status), SELECT (id) ON public.companies TO faktops;
GRANT INSERT (company_id,payload), SELECT (id,company_id,payload,attempts,next_attempt,sent),
      UPDATE (attempts,next_attempt,sent) ON public.faktops_leads TO faktops;
DO $$
DECLARE seq text;
BEGIN
    seq := pg_get_serial_sequence('public.companies', 'id');
    IF seq IS NOT NULL THEN EXECUTE format('GRANT USAGE ON SEQUENCE %s TO faktops', seq); END IF;
    seq := pg_get_serial_sequence('public.faktops_leads', 'id');
    IF seq IS NOT NULL THEN EXECUTE format('GRANT USAGE ON SEQUENCE %s TO faktops', seq); END IF;
END $$;
