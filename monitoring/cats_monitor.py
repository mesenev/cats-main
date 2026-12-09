#!/usr/bin/env python3
import argparse
import fcntl
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("CATS_NOTIFIER_CONFIG_DIR", "~/.config/cats-notifier")).expanduser()
STATE_FILE = Path(os.environ.get("CATS_NOTIFIER_STATE_FILE", "~/.local/state/cats-notifier/state.json")).expanduser()
SSH_HOST = os.environ.get("CATS_NOTIFIER_SSH_HOST", "cats@venus")
DIRECT_SSH_HOST = os.environ.get("CATS_NOTIFIER_DIRECT_SSH_HOST", "cats@venus")
FALLBACK_HOSTS = os.environ.get(
    "CATS_NOTIFIER_FALLBACK_HOSTS", "thesun,blucalc,blackcalc"
).replace(",", " ").split()
PROXY = os.environ.get("CATS_NOTIFIER_PROXY")
ACTIVE_ROUTE = "direct"
ACTIVE_FALLBACK = None
HOME_URL = "https://cats.mesenev.ru/"
RANK_URL = "https://cats.mesenev.ru/rank_table?cid=59148;json=1"
VPN_CHECK_URL = os.environ.get("CATS_NOTIFIER_VPN_URL", "https://www.google.com/generate_204")
FAILURE_THRESHOLD = 2
RECOVERY_THRESHOLD = 2
ALERT_DELAY_SECONDS = 600
REMINDER_SECONDS = 3600
LOG_INTERVAL_SECONDS = 3000
RESOURCE_INTERVAL_SECONDS = 9000
VERDICT_INTERVAL_SECONDS = 600
VERDICT_SEEN_SECONDS = 604800
VERDICT_LINK_LIMIT = 5
LOCAL_TIMEZONE = timezone(timedelta(hours=10), "VLAT")


@dataclass
class Check:
    key: str
    ok: bool
    message: str
    severity: str = "critical"
    threshold: int = FAILURE_THRESHOLD
    unreachable: bool = False
    suppressed: bool = False


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def format_timestamp(now):
    return datetime.fromtimestamp(now, LOCAL_TIMEZONE).strftime("%Y-%m-%d %H:%M:%S VLAT (UTC+10)")


def status_message_slot(now):
    local = datetime.fromtimestamp(now, LOCAL_TIMEZONE)
    date = local.date() if local.hour >= 21 else local.date() - timedelta(days=1)
    return date.isoformat()


def add_diagnostics(checks):
    if all(check.ok for check in checks):
        return
    report = "\n".join(
        f"{'OK' if check.ok else 'FAIL'}: {check.message}" for check in checks
    )
    for check in checks:
        if not check.ok:
            check.message += "\n\nCurrent status:\n" + report


def load_state():
    if not STATE_FILE.exists():
        return {
            "incidents": {},
            "check_count": 0,
            "last_log_check": 0,
            "last_resource_check": 0,
            "last_verdict_check": 0,
            "seen_verdicts": {},
        }
    with STATE_FILE.open() as f:
        state = json.load(f)
    state.setdefault("incidents", {})
    state.setdefault("check_count", 0)
    state.setdefault("last_log_check", 0)
    state.setdefault("last_resource_check", 0)
    state.setdefault("last_verdict_check", 0)
    state.setdefault("seen_verdicts", {})
    if "status_message_id" not in state:
        message_ids = [
            incident["telegram_message_id"]
            for incident in state["incidents"].values()
            if incident.get("telegram_message_id")
        ]
        if message_ids:
            state["status_message_id"] = max(message_ids)
    return state


def save_state(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".state-", dir=STATE_FILE.parent)
    try:
        with os.fdopen(fd, "w") as f:
            os.fchmod(f.fileno(), 0o600)
            json.dump(state, f, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, STATE_FILE)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def telegram_request(method, fields):
    token = (CONFIG_DIR / "telegram.token").read_text().strip()
    chat_id = (CONFIG_DIR / "telegram.chat_id").read_text().strip()
    body = urllib.parse.urlencode({
        "chat_id": chat_id,
        **fields,
    }).encode()
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/{method}", data=body
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        result = json.load(response)
    if not result.get("ok"):
        raise RuntimeError(f"Telegram rejected {method}")
    return result.get("result", {})


def send_telegram(text, silent=False):
    result = telegram_request("sendMessage", {
        "text": text,
        "disable_web_page_preview": "true",
        "disable_notification": "true" if silent else "false",
    })
    message_id = result.get("message_id")
    if not message_id:
        raise RuntimeError("Telegram response did not contain a message ID")
    return message_id


def edit_telegram(message_id, text):
    telegram_request("editMessageText", {
        "message_id": message_id,
        "text": text,
        "disable_web_page_preview": "true",
    })


def process_checks(state, checks, now):
    notifications = []
    incidents = state["incidents"]
    checks = [check for check in checks if not check.suppressed]
    for check in list(checks):
        collection_key = check.key + "_collection"
        if check.ok and collection_key in incidents:
            checks.append(Check(
                collection_key, True, f"{check.key}: log collection is healthy",
                "warning", threshold=1,
            ))
    for check in checks:
        incident = incidents.setdefault(check.key, {
            "active": False,
            "failures": 0,
            "successes": 0,
            "last_notified": 0,
        })
        incident["severity"] = check.severity
        incident["message"] = check.message
        incident["unreachable"] = check.unreachable
        if check.ok:
            incident["failures"] = 0
            incident.pop("first_failure", None)
            incident["successes"] += 1
            if incident.get("resolved_pending"):
                notifications.append((check.key, "RESOLVED", check.message))
            elif incident["active"] and incident["successes"] >= RECOVERY_THRESHOLD:
                incident["active"] = False
                incident["resolved_pending"] = True
                notifications.append((check.key, "RESOLVED", check.message))
            continue

        incident["successes"] = 0
        incident["failures"] += 1
        incident.setdefault("first_failure", now)
        incident.pop("resolved_pending", None)
        if incident["failures"] < check.threshold:
            continue
        if now - incident["first_failure"] < ALERT_DELAY_SECONDS:
            continue
        if not incident["active"]:
            incident["active"] = True
            incident["since"] = now
            incident["last_notified"] = 0
            notifications.append((check.key, check.severity.upper(), check.message))
        elif not incident["last_notified"]:
            notifications.append((check.key, check.severity.upper(), check.message))
        elif now - incident["last_notified"] >= REMINDER_SECONDS:
            notifications.append((check.key, f"REMINDER {check.severity.upper()}", check.message))
    return notifications


def format_status(state, checks, now):
    active = [
        (key, incident) for key, incident in state["incidents"].items()
        if incident.get("active")
    ]
    by_key = {check.key: check for check in checks}
    web = [check for check in checks if check.key in ("web_home", "web_rank")]
    venus = by_key.get("venus_containers")
    vpn = by_key.get("vpn")
    vpn_down = bool(vpn and not vpn.ok)
    web_unreachable = bool(web) and all(check.unreachable for check in web)
    route_down = bool(venus and venus.unreachable and web_unreachable)
    route_degraded = any(check.unreachable for check in web + ([venus] if venus else []))
    if vpn_down:
        connectivity = "UNKNOWN (no route)"
    else:
        connectivity = "DOWN" if route_down else "DEGRADED" if route_degraded else "OK"

    confirmed_failure = any(
        not check.ok and not check.unreachable and not check.suppressed for check in checks
    )
    confirmed_failure = confirmed_failure or any(
        not incident.get("unreachable", False) for _, incident in active
    )
    web_unknown = any(check.unreachable for check in web)
    if vpn_down or route_down:
        service = "UNKNOWN"
    elif confirmed_failure:
        service = "ATTENTION"
    elif web_unknown:
        service = "UNKNOWN"
    else:
        service = "OK"
    lines = [
        "CATS infrastructure",
        f"Venus connectivity: {connectivity} (from Mars)",
        f"CATS service: {service}",
        f"Completed check runs: {state['check_count']}",
        f"Tracked incidents: {len(active)}",
        "",
    ]
    checked_keys = {check.key for check in checks}
    for check in checks:
        unknown = check.key != "vpn" and (
            check.suppressed and not check.ok
            or check.unreachable and (route_down or check.key in ("web_home", "web_rank"))
        )
        label = "UNKNOWN" if unknown else "OK" if check.ok else "FAIL"
        lines.append(f"{label}: {check.message}")
    for key, incident in sorted(active):
        if key not in checked_keys:
            if vpn_down:
                lines.append(f"SUPPRESSED (no route): {key}: {incident['message']}")
            else:
                lines.append(f"ACTIVE: {incident['message']}")
    return "\n".join(lines)


def publish_status(state, checks, now):
    slot = status_message_slot(now)
    message_id = state.get("status_message_id")
    new_message = not message_id or state.get("status_message_slot", slot) != slot
    text = format_status(state, checks, now)
    vpn_down = any(check.key == "vpn" and not check.ok for check in checks)
    silent = vpn_down or not any(
        incident.get("active") for incident in state["incidents"].values()
    )
    try:
        if new_message:
            message_id = send_telegram(text, silent=silent)
        else:
            edit_telegram(message_id, text)
    except Exception as e:
        print(f"Telegram delivery failed: {type(e).__name__}: {e}", file=sys.stderr)
        return False
    state["status_message_id"] = message_id
    state["status_message_slot"] = slot
    state.pop("status_update_times", None)
    return True


def publish_notifications(state, notifications, now):
    delivered = True
    for key, kind, message in notifications:
        if kind == "RESOLVED":
            continue
        text = f"CATS {kind}: {key}\n{format_timestamp(now)}\n\n{message}"
        try:
            send_telegram(text, silent=False)
            state["incidents"][key]["last_notified"] = now
        except Exception as e:
            print(f"Telegram alert delivery failed: {type(e).__name__}: {e}", file=sys.stderr)
            delivered = False
    return delivered


def ssh_command(remote_command, direct=None, fallback=None, fresh=False):
    if direct is None:
        direct = ACTIVE_ROUTE == "direct"
    command = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
    if fresh:
        command.extend(["-o", "ControlPath=none"])
    if direct:
        command.extend(["-o", "ProxyCommand=none"])
    elif fallback:
        command.extend(["-o", f"ProxyJump={fallback}"])
    command.extend([DIRECT_SSH_HOST if fallback or direct else SSH_HOST, remote_command])
    return command


def proxied_http_request(url):
    curl = [
        "curl", "--silent", "--show-error", "--connect-timeout", "10",
        "--max-time", "15", "--proxy", PROXY, "--user-agent", "CATS-Monitor/1.0",
        "--write-out", "\n%{http_code}", url,
    ]
    if ACTIVE_FALLBACK:
        curl.remove("--proxy")
        curl.remove(PROXY)
        command = [
            "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "ControlPath=none", ACTIVE_FALLBACK, shlex.join(curl),
        ]
    else:
        command = curl
    result = run_command(command, timeout=20)
    if result.returncode:
        raise RuntimeError(f"curl exited with status {result.returncode}")
    body, separator, status = result.stdout.rpartition("\n")
    if not separator:
        raise RuntimeError("curl response did not contain an HTTP status")
    return int(status), body.encode()


def http_check_once(key, name, url, expect_json=False, expected_status=200):
    request = urllib.request.Request(url, headers={"User-Agent": "CATS-Monitor/1.0"})
    try:
        if PROXY and ACTIVE_ROUTE != "direct":
            status, body = proxied_http_request(url)
        else:
            with urllib.request.urlopen(request, timeout=15) as response:
                status = response.status
                body = response.read(2 * 1024 * 1024)
        if status != expected_status:
            return Check(key, False, f"{name} returned HTTP {status}")
        if expect_json:
            json.loads(body)
        return Check(key, True, f"{name} is healthy (HTTP {expected_status})")
    except urllib.error.HTTPError as e:
        return Check(key, False, f"{name} returned HTTP {e.code}")
    except json.JSONDecodeError:
        return Check(key, False, f"{name} returned invalid JSON")
    except Exception as e:
        return Check(key, False, f"{name} check failed: {type(e).__name__}: {e}", unreachable=True)


def http_check(key, name, url, expect_json=False, expected_status=200):
    for attempt in range(3):
        check = http_check_once(key, name, url, expect_json, expected_status)
        if check.ok:
            return check
        if attempt < 2:
            time.sleep(3)
    return check


def venus_ssh_accessible(direct=False, fallback=None):
    try:
        return run_command(
            ssh_command("true", direct=direct, fallback=fallback, fresh=True),
            timeout=20,
        ).returncode == 0
    except Exception:
        return False


def vpn_check():
    global ACTIVE_ROUTE, ACTIVE_FALLBACK
    ACTIVE_ROUTE = "direct"
    ACTIVE_FALLBACK = None
    if venus_ssh_accessible(direct=True):
        return Check("vpn", True, "Venus direct route is healthy", suppressed=True)

    for host in FALLBACK_HOSTS:
        if venus_ssh_accessible(fallback=host):
            ACTIVE_ROUTE = "mesh"
            ACTIVE_FALLBACK = host
            return Check(
                "vpn", True, f"Direct route is unavailable; using mesh fallback via {host}",
                suppressed=True,
            )

    ACTIVE_ROUTE = "proxy"
    check = http_check("vpn", "VPN/proxy", VPN_CHECK_URL, expected_status=204)
    check.suppressed = True
    if venus_ssh_accessible():
        check.ok = True
        check.unreachable = False
        check.message = "Direct and mesh routes are unavailable; using proxy"
        return check

    ACTIVE_ROUTE = "direct"
    return Check(
        "vpn", False,
        "No direct, mesh, or proxy route to Venus; reporting connectivity failure",
        unreachable=True,
    )


def run_command(command, timeout=25):
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)


def docker_status(remote=False):
    format_string = "{{.Names}}|{{.Status}}"
    if remote:
        command = ssh_command(
            f"docker ps -a --format '{format_string}'", fallback=ACTIVE_FALLBACK,
        )
    else:
        command = ["docker", "ps", "-a", "--format", format_string]
    return run_command(command)


def parse_docker_status(output):
    result = {}
    for line in output.splitlines():
        name, separator, status = line.partition("|")
        if separator:
            result[name] = status
    return result


def container_check(remote=False):
    key = "venus_containers" if remote else "d948_judge"
    name = "Venus" if remote else "d948"
    try:
        result = docker_status(remote)
    except Exception as e:
        return Check(
            key, False, f"{name} accessibility/container check failed: {type(e).__name__}",
            unreachable=remote,
        )
    if result.returncode:
        return Check(
            key, False, f"{name} accessibility/container status command failed",
            unreachable=remote,
        )
    statuses = parse_docker_status(result.stdout)
    problems = []
    required = ("cats-main", "cats-database", "cats-judge") if remote else ("cats-judge",)
    summary = []
    for container in required:
        status = statuses.get(container)
        label = "cats-judge (Fox)" if remote and container == "cats-judge" else container
        summary.append(f"{label}: {status or 'absent'}")
        if not status:
            problems.append(f"{container} is absent")
        elif not status.startswith("Up"):
            problems.append(f"{container}: {status}")
    database = statuses.get("cats-database", "")
    if remote and database.startswith("Up") and "healthy" not in database:
        problems.append(f"cats-database: {database}")
    accessibility = f"{name} is accessible" if remote else f"{name} Docker is accessible"
    return Check(key, not problems, accessibility + "; " + "; ".join(summary))


def remote_logs(container):
    return run_command(
        ssh_command(f"docker logs --since 6m {container} 2>&1", fallback=ACTIVE_FALLBACK),
        timeout=35,
    )


def query_verdict_db(sql):
    remote = r'''
import json, os, subprocess, sys
info = json.loads(subprocess.check_output(["docker", "inspect", "cats-main"]))[0]
config = dict(item.split("=", 1) for item in info["Config"]["Env"] if "=" in item)
config_path = next(mount["Source"] for mount in info["Mounts"]
    if mount["Destination"] == "/app/cgi-bin/cats-problem/CATS/Config.pm")
db = subprocess.check_output([
    "perl", "-e",
    'require $ARGV[0]; print join(chr(0), $CATS::Config::db->{user}, '
    '$CATS::Config::db->{password}, $CATS::Config::db->{name})',
    config_path,
], text=True)
db_user, db_password, db_name = db.split("\0")
env = os.environ.copy()
env["PGPASSWORD"] = db_password
result = subprocess.run([
    "psql", "-w", "-h", "127.0.0.1", "-p", config.get("POSTGRES_HOST_PORT", "8019"),
    "-U", db_user, "-d", db_name, "-Atq", "-F", "\t",
    "-v", "ON_ERROR_STOP=1", "-c", sys.argv[1],
], env=env, text=True, capture_output=True)
print(result.stdout, end="")
sys.exit(result.returncode)
'''
    result = run_command(
        ssh_command(shlex.join(["python3", "-c", remote, sql]), fallback=ACTIVE_FALLBACK),
        timeout=40,
    )
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"Verdict query failed: {detail}" if detail else "Verdict query failed")
    return result.stdout


def parse_verdict_events(output):
    events = []
    for row in output.splitlines():
        fields = row.split("\t")
        if len(fields) != 6 or not fields[0].isdigit():
            continue
        events.append({
            "id": int(fields[0]),
            "state": int(fields[1]),
            "contest_id": int(fields[2]) if fields[2] else None,
            "problem_id": int(fields[3]),
            "judge": fields[4],
            "event_time": fields[5],
        })
    return events


def recent_verdicts():
    return parse_verdict_events(query_verdict_db("""
        BEGIN READ ONLY;
        SELECT R.id, R.state, R.contest_id, R.problem_id, COALESCE(J.nick, 'unknown'),
            COALESCE(R.result_time, R.submit_time)::text
        FROM reqs R LEFT JOIN judges J ON J.id = R.judge_id
        WHERE R.state IN (1, 16)
            AND COALESCE(R.result_time, R.submit_time) >= CURRENT_TIMESTAMP - INTERVAL '2 hours'
        ORDER BY R.id DESC LIMIT 50;
        COMMIT;
    """))


def stuck_testing():
    return parse_verdict_events(query_verdict_db("""
        BEGIN READ ONLY;
        SELECT R.id, R.state, R.contest_id, R.problem_id, COALESCE(J.nick, 'unknown'),
            COALESCE(
                (SELECT MAX(B.start_time) FROM jobs B WHERE B.req_id = R.id AND B.state = 1),
                (SELECT MAX(B.finish_time) FROM jobs B WHERE B.req_id = R.id),
                R.test_time, R.submit_time)::text AS last_activity
        FROM reqs R LEFT JOIN judges J ON J.id = R.judge_id
        WHERE R.state = 3 AND COALESCE(
            (SELECT MAX(B.start_time) FROM jobs B WHERE B.req_id = R.id AND B.state = 1),
            (SELECT MAX(B.finish_time) FROM jobs B WHERE B.req_id = R.id),
            R.test_time, R.submit_time) < CURRENT_TIMESTAMP - INTERVAL '30 minutes'
        ORDER BY last_activity ASC LIMIT 50;
        COMMIT;
    """))


def format_verdicts(label, events):
    lines = [f"{label}: {len(events)} new"]
    for event in events[:VERDICT_LINK_LIMIT]:
        link = f"{HOME_URL}run_details?rid={event['id']}"
        if event["contest_id"]:
            link += f";cid={event['contest_id']}"
        details = f"{event['judge']}: request {event['id']}, problem {event['problem_id']}"
        if event["state"] == 3:
            details += f", last activity {event['event_time']}"
        lines.append(details + "\n" + link)
    return "\n".join(lines)


def verdict_checks(state, now):
    seen = state["seen_verdicts"]
    for key, timestamp in list(seen.items()):
        if now - timestamp >= VERDICT_SEEN_SECONDS:
            del seen[key]
    try:
        events = recent_verdicts() + stuck_testing()
    except Exception as e:
        return [Check(
            "verdict_collection", False,
            f"Could not collect UH/SV/T verdicts: {type(e).__name__}", "warning",
            unreachable=True,
        )]
    new = {1: [], 3: [], 16: []}
    for event in events:
        key = f"{event['id']}:{event['state']}:{event['event_time']}"
        if key in seen:
            continue
        seen[key] = now
        new[event["state"]].append(event)

    def make_check(key, label, state_code, severity):
        events = new[state_code]
        incident = state["incidents"].get(key, {})
        if not events and incident.get("active"):
            message = incident["message"]
        else:
            message = format_verdicts(label, events) if events else f"No new {label} verdicts"
        return Check(key, not events, message, severity, threshold=1)

    return [
        make_check("judge_uh", "UH", 1, "critical"),
        make_check("judge_testing_stuck", "stuck T", 3, "critical"),
        make_check("judge_sv", "security violation", 16, "warning"),
        Check("verdict_collection", True, "UH/SV/T verdict collection is healthy", "warning", threshold=1),
    ]


def log_checks(include_d948=True):
    sources = [
        ("database_crash", "PostgreSQL crash/recovery detected", remote_logs("cats-database"),
         re.compile(r"PANIC|untracked child process.*exited|database system was not properly shut down", re.I), 1),
        ("main_database_errors", "Venus main reports repeated database disconnections", remote_logs("cats-main"),
         re.compile(r"no connection to the server", re.I), 2),
        ("fox_database_errors", "Fox judge reports repeated database disconnections", remote_logs("cats-judge"),
         re.compile(r"DBI error|no connection to the server", re.I), 2),
    ]
    if include_d948:
        sources.extend([
            ("d948_uh", "d948 judge produced an unhandled verdict", run_command(["docker", "logs", "--since", "6m", "cats-judge"]),
             re.compile(r"\bUH\b|==>\s*unhandled", re.I), 1),
            ("d948_api_errors", "d948 judge is repeatedly receiving Web API errors", run_command(["docker", "logs", "--since", "6m", "cats-judge"]),
             re.compile(r"Error: 5\d\d", re.I), 5),
        ])
    checks = []
    for key, message, result, pattern, minimum in sources:
        if result.returncode:
            checks.append(Check(
                key + "_collection", False, f"Could not collect logs for {key}", "warning",
                unreachable=not key.startswith("d948_"),
            ))
            continue
        count = sum(1 for line in result.stdout.splitlines() if pattern.search(line))
        checks.append(Check(key, count < minimum, message if count >= minimum else f"{key}: no new critical entries", threshold=1))
    return checks


def resource_check(remote=False):
    name = "Venus" if remote else "d948"
    key = name.lower() + "_resources"
    command = "df -P / && free -m"
    try:
        result = run_command(
            ssh_command(command, fallback=ACTIVE_FALLBACK)
        ) if remote else run_command(["bash", "-c", command])
    except Exception as e:
        return Check(
            key, False, f"{name} resource check failed: {type(e).__name__}", "warning",
            unreachable=remote,
        )
    if result.returncode:
        return Check(
            key, False, f"{name} resource command failed", "warning", unreachable=remote,
        )
    disk = re.search(r"^/\S+\s+\S+\s+\S+\s+\S+\s+(\d+)%\s+/$", result.stdout, re.M)
    memory = re.search(r"^Mem:\s+.*?\s+(\d+)\s*$", result.stdout, re.M)
    if not disk or not memory:
        return Check(key, False, f"{name} resource output could not be parsed", "warning")
    percent = int(disk.group(1))
    available = int(memory.group(1))
    problems = []
    if percent >= 90:
        problems.append(f"root filesystem is {percent}% full")
    if available < 256:
        problems.append(f"only {available} MiB memory is available")
    message = "; ".join(problems) if problems else f"{name} resources are normal (disk {percent}%, memory available {available} MiB)"
    return Check(key, not problems, message, "warning")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--test-telegram", action="store_true")
    parser.add_argument("--show-state", action="store_true")
    parser.add_argument("--web-only", action="store_true")
    parser.add_argument("--disable-d948", action="store_true")
    args = parser.parse_args()
    if args.test_telegram:
        text = "CATS notifier: Telegram delivery test successful."
        message_id = send_telegram(text)
        edit_telegram(message_id, text + "\n\nEDIT TEST: original message updated successfully.")
        print("Telegram delivery and edit tests passed")
        return 0

    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with (STATE_FILE.parent / ".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = load_state()
        if args.show_state:
            print(json.dumps(state, indent=2, sort_keys=True))
            return 0
        now = time.time()
        checks = []
        vpn_down = False
        if PROXY:
            checks.append(vpn_check())
            vpn_down = not checks[0].ok
        if vpn_down:
            checks.extend([
                Check("web_home", False, "CATS homepage is unknown while VPN is down",
                      unreachable=True, suppressed=True),
                Check("web_rank", False, "CATS rank-table JSON is unknown while VPN is down",
                      unreachable=True, suppressed=True),
            ])
            if not args.web_only:
                checks.append(Check(
                    "venus_containers", False, "Venus containers are unknown while VPN is down",
                    unreachable=True, suppressed=True,
                ))
        else:
            checks.extend([
                http_check("web_home", "CATS homepage", HOME_URL),
                http_check("web_rank", "CATS rank-table JSON", RANK_URL, expect_json=True),
            ])
            if not args.web_only:
                checks.append(container_check(remote=True))
                if not args.disable_d948:
                    checks.append(container_check())
            if not args.web_only and now - state["last_verdict_check"] >= VERDICT_INTERVAL_SECONDS:
                checks.extend(verdict_checks(state, now))
                state["last_verdict_check"] = now
            if not args.web_only and now - state["last_log_check"] >= LOG_INTERVAL_SECONDS:
                try:
                    checks.extend(log_checks(include_d948=not args.disable_d948))
                except Exception as e:
                    checks.append(Check("log_collection", False, f"Log collection failed: {type(e).__name__}", "warning"))
                state["last_log_check"] = now
            if not args.web_only and now - state["last_resource_check"] >= RESOURCE_INTERVAL_SECONDS:
                checks.append(resource_check(remote=True))
                if not args.disable_d948:
                    checks.append(resource_check())
                state["last_resource_check"] = now
        state["check_count"] += 1
        notifications = process_checks(state, checks, now)
        alerts_delivered = publish_notifications(state, notifications, now)
        status_delivered = publish_status(state, checks, now)
        delivered = alerts_delivered and status_delivered
        if status_delivered:
            for key, kind, _ in notifications:
                if kind == "RESOLVED":
                    state["incidents"].pop(key, None)
        save_state(state)
        active = sum(1 for incident in state["incidents"].values() if incident["active"])
        print(f"{utc_now()} checks={len(checks)} active_incidents={active} delivered={delivered}")
        return 0 if delivered else 1


if __name__ == "__main__":
    raise SystemExit(main())
