# CATS infrastructure operations

This is the operational runbook for CATS. It records current practice; older agent
history contains direct file copies and ad hoc production edits that are no longer
allowed.

## Safety and deployment policy

- Treat production as read-only unless the user explicitly authorizes a specific
  maintenance operation. Read-only SSH, HTTP checks, `docker ps`, `docker logs`,
  `docker inspect`, `docker port`, and SQL inside `READ ONLY` transactions are allowed.
- **Never run `docker exec` on Venus.** This ban has no administrative exception.
  Local `docker exec` on d948 is allowed when the d948 instructions require it.
- Never write directly to the production database or change verdicts through SQL.
  Use the CATS web interface for authorized administrative changes and report
  insufficient account permissions instead of bypassing them.
- Transfer source changes through commits on `master`: test, commit, push, deploy the
  commit, then verify the deployed revision and a clean `git status`. Do not deploy
  working-tree files with SCP or edit production sources in place.
- Preserve host-local configuration and generated files, especially `.env`,
  `postgres-etc/`, `Config-judge.pm`, `local-judge.xml`, and compiled spawner binaries.
- Restart a judge only while it is idle. Do not replace a running judge's files or
  recreate it during an active job.
- Do not prune Docker volumes or registry data without explicit authorization.
- Configuration, logs, database dumps, session IDs, credentials, tokens, and submitted
  source code are sensitive. Do not print them wholesale, commit them, or upload them.

## Host and service map

### Venus production

- SSH: `cats@venus`.
- Repository: `/home/cats/cats/cats-main`.
- `cats-main`: Apache/mod_perl web application; the repository is bind-mounted at
  `/app`. Host port `127.0.0.1:8020` maps to container port 80.
- `cats-database`: PostgreSQL 18. Host port `127.0.0.1:8019` maps to container port
  5432. Its data and configuration are persistent; the database must remain healthy.
- `cats-judge`: the production judge, also called **Fox**. Fox is a container on Venus,
  not another host. It uses `DirectDatabase` and the `cats-judge/` subtree bind-mounted
  at `/app`.
- `registry`: the private Docker registry. Host port `127.0.0.1:5000` is loopback-only;
  HTTPS is provided by nginx. HTTP 401 from `/v2/` is the expected authentication
  response, not an outage.
- Public health endpoints are `https://cats.mesenev.ru/` and
  `https://cats.mesenev.ru/rank_table?cid=59148;json=1`.

### Database roles and configuration

- `cats_app` owns the application schema and is used by `cats-main` and database
  backups. Venus stores its connection settings in `/home/cats/Config-main.pm`.
- `cats_judge` is a non-superuser role used by Fox and d948. Its privileges are
  maintained in `sql/postgres/judge_grants.sql`; update and test that script whenever
  judge queries require new tables, columns, sequences, or functions.
- Fox reads `/home/cats/Config-judge.pm`; d948 reads
  `~/ya_disk/study/judge/Config.pm`. Both configurations use `cats_judge`.
- The judge containers use `judge.env`, which must not contain application database
  credentials. The shared `.env` is supplied to the main and database services only.
- The log collector reads `Config-main.pm` for `pg_dump`. Recreate containers after
  changing `env_file`; a plain restart does not reload environment files.
- Keep `Config-main.pm` readable by Apache through its `www-data` read ACL rather than
  making it world-readable. `Config-judge.pm` is group-readable by `www-data` on Venus.

### thesun / d948 development host

The host `mesenev-d948` is named **`thesun`** in the SSH mesh. The local d948 judge,
log collector, audit state, and canonical off-host database backups all live there.
The judge is a plain copy at `~/d948-judge`, not a git checkout. Follow the repository
`AGENTS.md` for archive-based updates, mounted configuration, preservation of `cmd/sp`,
idle-only recreation, and local package testing. Do not clone a nested repository there.

### Mars watcher

- Source is tracked in `monitoring/`; the deployed copy is
  `mesenev@mars:/home/mesenev/monitoring/`.
- Cron runs every ten minutes and appends to
  `~/.local/state/cats-notifier/cron.log`. State is in the same directory.
- The deployed command uses `cats@venus-via-proxy`, the local SOCKS proxy, and
  `--disable-d948`. Do not remove `--disable-d948`: the d948 checks currently assume
  local execution and would otherwise inspect Mars incorrectly.
- Venus connectivity and CATS health are deliberately separate. A proxy/VPN failure
  must not be reported as proof that CATS is down.
- Deploy monitor changes from a pushed commit, for example with `git archive`, rather
  than historical SCP workflows. Preserve credentials, state, logs, and cron.
- Run `monitoring/test_cats_monitor.py` before deployment and inspect the live cron
  output afterward.

### Mars standalone package checker

Mars also provides package testing for the `claude` account without giving that
account Docker privileges.

- Judge home: `/home/mesenev/judge`.
- Container: `mars-judge`, managed by `mesenev` through
  `/home/mesenev/judge/bin/judge-service` with `status`, `start`, `restart`, and
  `recreate` commands.
- Source revision is recorded in `/home/mesenev/judge/SOURCE_COMMIT`; the source tree is
  mounted read-only at `/app`, and persistent judge state is under
  `/home/mesenev/judge/work`.
- It is standalone: no published ports, CATS web service, database connection, or
  production credentials. The idle container is intentional; this is an on-demand
  package checker, not a queue-polling judge.
- Claude uses `/home/claude/.local/bin/judge-mars`. Its dedicated SSH key is restricted
  to `/home/mesenev/judge/bin/mars-judge-gateway`; normal shells, forwarding, arbitrary
  commands, host paths, and arbitrary Docker operations are rejected.
- Package runs are serialized and have archive, file-count, unpacked-size, path, and
  execution-time limits. Do not launch concurrent runs or broaden the gateway into a
  general administration interface.
- Never add `claude` to the Docker group, use sudo from that account, access other
  users' files, or bypass the forced command. A normal login as `mesenev` would make
  the Docker restriction meaningless because the judge container is privileged.
- The wrapper files are currently outside this repository. Do not modify them ad hoc;
  represent any intended change in a pushed commit before deployment.

Normal usage as `claude` on Mars:

```bash
judge-mars <package-dir-or-zip> [solution ...] [--table] [--de N]
```

With no solution list, every `<Solution>` in the package XML runs. Treat `no verdict`,
SSH failures, and initialization failures as infrastructure/package errors, not as
solution verdicts. To verify the service, use a small known OK/WA package, compare the
actual verdict lines, check that temporary jobs are removed, and confirm that direct
Docker access as `claude` still fails.

## Mandatory infrastructure-check procedure

Every infrastructure or log check must collect fresh logs **and create a new PostgreSQL
backup**. A container/web status check alone does not satisfy this procedure.

1. From thesun (d948), run:

   ```bash
   python3 -I /home/mesenev/.config/kimi-code/skills/cats-logs/collect_cats_logs.py
   ```

   The collector is read-only on production. It incrementally collects Venus
   main/database/judge, d948 judge, and Venus nginx access/error logs, then streams
   `pg_dump` over SSH. It does not use `docker exec` or create a backup on Venus.

2. Read the printed batch path, `manifest.json`, and log timespan. Check every source's
   status and warnings. Do not claim a complete audit if any source failed or was
   skipped. Inspect only new log entries, including any rotated-remainder file, for
   HTTP 5xx, UH, checker/internal errors, database failures, restarts, and resource
   pressure. Ordinary CE/RE/WA/TL/ML verdicts are not infrastructure failures.

3. Verify the new dump independently:

   ```bash
   gzip -t <backup-path-from-manifest>
   ```

   Confirm that `database_backup.status` is `ok` and record its path and compressed
   size. The collector also checks the PostgreSQL header and completion marker and
   publishes the dump atomically.

4. Check current service health, not only historical logs:

   ```bash
   ssh cats@venus 'docker ps -a; df -h /; free -h'
   docker ps -a
   df -h /
   curl -fsS -o /dev/null -w 'home=%{http_code}\n' https://cats.mesenev.ru/
   curl -fsS -o /dev/null -w 'rank=%{http_code}\n' \
     'https://cats.mesenev.ru/rank_table?cid=59148;json=1'
   ```

   Also inspect Mars's monitor cron log and `mars-judge` status. When reviewing recent
   submissions, use read-only SQL and distinguish new UH/SV/stuck-T requests from old
   stale requests and ordinary contestant verdicts.

5. Report the actual log timespan, batch path, backup path/size, collection gaps,
   service/container health, disk pressure, recent judging anomalies, and anything not
   verified. Leave production unchanged unless a repair was explicitly requested.

## Backup storage and limitations

- Canonical off-host dumps are
  `~/ya_disk/study/cats_backups/cats-<UTC timestamp>.sql.gz` on thesun (d948).
- Incremental audit state and raw log batches are under `~/.local/state/cats-log-audit/`
  on thesun; the latest successful source cursors are in
  `state.json`, and each batch has its own `manifest.json`.
- Backups are created **when the collector runs**, not by a separate cron schedule.
  A gap in dump timestamps means the collector was not run; check the manifest and
  state before claiming that backups were lost.
- There is no automatic pruning. Do not delete old dumps merely to reclaim space.
- Gzip/header/completion checks are integrity checks, not a full restore drill. No
  current procedure proves restoration into a scratch PostgreSQL instance; say so when
  discussing recoverability.
- Venus-local historical archives and `cgi-bin/backup.pl` are not the canonical current
  backup flow. In particular, the legacy script assumes the configured database host
  and port 5432, while the collector correctly discovers Venus's loopback-published
  PostgreSQL port.
