REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM cats_judge;
REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM cats_judge;
REVOKE ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA public FROM cats_judge;
REVOKE CREATE ON SCHEMA public FROM cats_judge;

SELECT format('GRANT CONNECT ON DATABASE %I TO cats_judge', current_database()) \gexec
GRANT USAGE ON SCHEMA public TO cats_judge;

GRANT SELECT (id, login, sid) ON TABLE public.accounts TO cats_judge;
GRANT UPDATE (sid, last_login, last_ip) ON TABLE public.accounts TO cats_judge;

GRANT SELECT ON TABLE
    public.default_de,
    public.contests,
    public.contest_accounts,
    public.contest_sites,
    public.limits,
    public.problems,
    public.problem_sources,
    public.problem_sources_local,
    public.problem_sources_imported,
    public.problem_snippets,
    public.problem_judges,
    public.testsets,
    public.req_groups,
    public.sources,
    public.job_sources
TO cats_judge;

GRANT SELECT ON TABLE public.reqs TO cats_judge;
GRANT UPDATE (state, failed_test, result_time, judge_id, test_time, testsets)
    ON TABLE public.reqs TO cats_judge;

GRANT SELECT, INSERT ON TABLE public.jobs TO cats_judge;
GRANT UPDATE (state, judge_id, start_time, finish_time, testsets)
    ON TABLE public.jobs TO cats_judge;
GRANT SELECT, INSERT, DELETE ON TABLE public.jobs_queue TO cats_judge;
GRANT SELECT, INSERT, DELETE ON TABLE public.req_details TO cats_judge;
GRANT INSERT ON TABLE public.solution_output TO cats_judge;
GRANT INSERT ON TABLE public.logs TO cats_judge;

GRANT SELECT ON TABLE public.contest_problems TO cats_judge;
GRANT UPDATE (status) ON TABLE public.contest_problems TO cats_judge;

GRANT SELECT ON TABLE public.tests TO cats_judge;
GRANT UPDATE (in_file, in_file_size, in_file_hash, out_file, out_file_size)
    ON TABLE public.tests TO cats_judge;

GRANT SELECT ON TABLE public.snippets TO cats_judge;
GRANT UPDATE (text) ON TABLE public.snippets TO cats_judge;

GRANT SELECT ON TABLE public.judges TO cats_judge;
GRANT UPDATE (is_alive, alive_date, version) ON TABLE public.judges TO cats_judge;

GRANT SELECT, INSERT, DELETE ON TABLE public.req_de_bitmap_cache TO cats_judge;
GRANT SELECT, INSERT ON TABLE public.problem_de_bitmap_cache TO cats_judge;
GRANT UPDATE (version, de_bits1, de_bits2)
    ON TABLE public.problem_de_bitmap_cache TO cats_judge;
GRANT SELECT, INSERT ON TABLE public.judge_de_bitmap_cache TO cats_judge;
GRANT UPDATE (version, de_bits1, de_bits2)
    ON TABLE public.judge_de_bitmap_cache TO cats_judge;

GRANT SELECT, USAGE ON SEQUENCE public.key_seq TO cats_judge;
GRANT SELECT, USAGE ON SEQUENCE public.de_bitmap_cache_seq TO cats_judge;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO cats_judge;
