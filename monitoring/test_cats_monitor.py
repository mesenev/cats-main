import io
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import call, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cats_monitor as monitor


class IncidentTests(unittest.TestCase):
    def setUp(self):
        self.state = {"incidents": {}, "check_count": 0}
        monitor.ACTIVE_ROUTE = "direct"
        monitor.ACTIVE_FALLBACK = None

    def test_failure_alert_waits_ten_minutes_then_recovers(self):
        failed = monitor.Check("web", False, "HTTP 500")
        healthy = monitor.Check("web", True, "HTTP 200")
        self.assertEqual(monitor.process_checks(self.state, [failed], 1), [])
        self.assertEqual(monitor.process_checks(self.state, [failed], 2), [])
        notifications = monitor.process_checks(self.state, [failed], 601)
        self.assertEqual([n[:2] for n in notifications], [("web", "CRITICAL")])
        self.assertEqual(monitor.process_checks(self.state, [healthy], 602), [])
        notifications = monitor.process_checks(self.state, [healthy], 603)
        self.assertEqual([n[:2] for n in notifications], [("web", "RESOLVED")])

    def test_single_run_failure_alerts_only_after_ten_minutes(self):
        failed = monitor.Check("logs", False, "collection failed", threshold=1)
        self.assertEqual(monitor.process_checks(self.state, [failed], 100), [])
        notifications = monitor.process_checks(self.state, [failed], 700)
        self.assertEqual([n[:2] for n in notifications], [("logs", "CRITICAL")])

    def test_transient_failure_does_not_alert(self):
        failed = monitor.Check("web", False, "HTTP 500")
        healthy = monitor.Check("web", True, "HTTP 200")
        monitor.process_checks(self.state, [failed], 1)
        monitor.process_checks(self.state, [healthy], 2)
        self.assertEqual(monitor.process_checks(self.state, [failed], 3), [])
        self.assertEqual(monitor.process_checks(self.state, [failed], 602), [])

    def test_healthy_log_check_recovers_collection_incident(self):
        self.state["incidents"]["database_crash_collection"] = {
            "active": True,
            "failures": 2,
            "successes": 0,
            "last_notified": 1,
        }
        healthy = monitor.Check("database_crash", True, "no critical entries")
        self.assertEqual(monitor.process_checks(self.state, [healthy], 2), [])
        notifications = monitor.process_checks(self.state, [healthy], 3)
        self.assertIn(("database_crash_collection", "RESOLVED"), [n[:2] for n in notifications])

    def test_active_incident_does_not_repeat_every_minute(self):
        failed = monitor.Check("web", False, "HTTP 500")
        monitor.process_checks(self.state, [failed], 1)
        monitor.process_checks(self.state, [failed], 2)
        monitor.process_checks(self.state, [failed], 601)
        self.state["incidents"]["web"]["last_notified"] = 601
        self.assertEqual(monitor.process_checks(self.state, [failed], 602), [])
        notifications = monitor.process_checks(self.state, [failed], 4202)
        self.assertEqual(notifications[0][1], "REMINDER CRITICAL")

    def test_failed_delivery_retries_alert(self):
        failed = monitor.Check("web", False, "HTTP 500")
        monitor.process_checks(self.state, [failed], 1)
        monitor.process_checks(self.state, [failed], 2)
        monitor.process_checks(self.state, [failed], 601)
        notifications = monitor.process_checks(self.state, [failed], 602)
        self.assertEqual(notifications[0][1], "CRITICAL")

    def test_incident_alert_is_new_audible_message(self):
        self.state["incidents"]["web"] = {"active": True, "last_notified": 0}
        with patch.object(monitor, "send_telegram", return_value=90) as send:
            self.assertTrue(monitor.publish_notifications(
                self.state, [("web", "CRITICAL", "HTTP 500")], 2
            ))
        send.assert_called_once_with(
            "CATS CRITICAL: web\n1970-01-01 10:00:02 VLAT (UTC+10)\n\nHTTP 500",
            silent=False,
        )
        self.assertEqual(self.state["incidents"]["web"]["last_notified"], 2)

    def test_failed_incident_alert_remains_pending(self):
        self.state["incidents"]["web"] = {"active": True, "last_notified": 0}
        with patch.object(monitor, "send_telegram", side_effect=RuntimeError("failed")):
            self.assertFalse(monitor.publish_notifications(
                self.state, [("web", "CRITICAL", "HTTP 500")], 2
            ))
        self.assertEqual(self.state["incidents"]["web"]["last_notified"], 0)

    def test_resolved_incident_does_not_create_alert_message(self):
        with patch.object(monitor, "send_telegram") as send:
            self.assertTrue(monitor.publish_notifications(
                self.state, [("web", "RESOLVED", "HTTP 200")], 2
            ))
        send.assert_not_called()

    def test_first_status_creates_the_only_message(self):
        self.state["check_count"] = 1
        with patch.object(monitor, "send_telegram", return_value=77) as send, \
                patch.object(monitor, "edit_telegram") as edit:
            self.assertTrue(monitor.publish_status(
                self.state, [monitor.Check("web", True, "HTTP 200")], 2
            ))
        edit.assert_not_called()
        send.assert_called_once_with(
            "CATS infrastructure\nVenus connectivity: OK (from Mars)\nCATS service: OK\n"
            "Completed check runs: 1\nTracked incidents: 0\n\nOK: HTTP 200",
            silent=True,
        )
        self.assertEqual(self.state["status_message_id"], 77)

    def test_new_status_with_active_incident_is_audible(self):
        self.state["incidents"]["web"] = {"active": True, "message": "HTTP 500"}
        with patch.object(monitor, "send_telegram", return_value=77) as send, \
                patch.object(monitor, "edit_telegram") as edit:
            self.assertTrue(monitor.publish_status(
                self.state, [monitor.Check("web", False, "HTTP 500")], 2
            ))
        edit.assert_not_called()
        self.assertFalse(send.call_args.kwargs["silent"])

    def test_later_status_edits_same_message_without_update_history(self):
        self.state.update(
            check_count=2, status_message_id=77, status_message_slot=monitor.status_message_slot(2),
            status_update_times=[1],
        )
        with patch.object(monitor, "send_telegram") as send, \
                patch.object(monitor, "edit_telegram") as edit:
            self.assertTrue(monitor.publish_status(
                self.state, [monitor.Check("web", False, "HTTP 500")], 2
            ))
        send.assert_not_called()
        edit.assert_called_once()
        self.assertIn("Completed check runs: 2", edit.call_args.args[1])
        self.assertIn("CATS service: ATTENTION", edit.call_args.args[1])
        self.assertNotIn("Update times", edit.call_args.args[1])
        self.assertNotIn("status_update_times", self.state)

    def test_status_still_edits_after_three_hours(self):
        self.state.update(
            check_count=3, status_message_id=77, status_message_sent=100,
        )
        with patch.object(monitor, "send_telegram") as send, \
                patch.object(monitor, "edit_telegram") as edit:
            self.assertTrue(monitor.publish_status(
                self.state, [monitor.Check("web", True, "HTTP 200")], 10900
            ))
        send.assert_not_called()
        edit.assert_called_once()
        self.assertEqual(self.state["status_message_id"], 77)

    def test_nine_pm_creates_one_new_message(self):
        before = monitor.datetime(
            2026, 11, 27, 20, 50, tzinfo=monitor.LOCAL_TIMEZONE
        ).timestamp()
        at_nine = monitor.datetime(
            2026, 11, 27, 21, 0, tzinfo=monitor.LOCAL_TIMEZONE
        ).timestamp()
        later = at_nine + 600
        self.state.update(
            check_count=4, status_message_id=77,
            status_message_slot=monitor.status_message_slot(before),
        )
        with patch.object(monitor, "send_telegram", return_value=78) as send, \
                patch.object(monitor, "edit_telegram") as edit:
            self.assertTrue(monitor.publish_status(
                self.state, [monitor.Check("web", True, "HTTP 200")], at_nine
            ))
            send.assert_called_once()
            edit.assert_not_called()
            self.assertEqual(self.state["status_message_id"], 78)

            self.assertTrue(monitor.publish_status(
                self.state, [monitor.Check("web", True, "HTTP 200")], later
            ))
            send.assert_called_once()
            edit.assert_called_once()
            self.assertEqual(edit.call_args.args[0], 78)

    def test_unchecked_active_incident_remains_visible(self):
        self.state["incidents"]["logs"] = {
            "active": True,
            "message": "database disconnected",
        }
        text = monitor.format_status(
            self.state, [monitor.Check("web", True, "HTTP 200")], 2
        )
        self.assertIn("ACTIVE: database disconnected", text)
        self.assertIn("Tracked incidents: 1", text)

    def test_total_route_failure_makes_service_status_unknown(self):
        self.state["incidents"]["old"] = {"active": True, "message": "old incident"}
        checks = [
            monitor.Check("web_home", False, "homepage timeout", unreachable=True),
            monitor.Check("web_rank", False, "rank timeout", unreachable=True),
            monitor.Check("venus_containers", False, "SSH timeout", unreachable=True),
        ]
        text = monitor.format_status(self.state, checks, 2)
        self.assertIn("Venus connectivity: DOWN (from Mars)", text)
        self.assertIn("CATS service: UNKNOWN", text)
        self.assertIn("UNKNOWN: homepage timeout", text)

    def test_vpn_failure_makes_venus_unknown_and_suppresses_alerts(self):
        self.state["incidents"]["verdict_collection"] = {
            "active": True, "message": "old collection failure", "last_notified": 1,
        }
        checks = [
            monitor.Check("vpn", False, "VPN timeout", unreachable=True, suppressed=True),
            monitor.Check("web_home", False, "homepage unknown", unreachable=True, suppressed=True),
            monitor.Check("web_rank", False, "rank unknown", unreachable=True, suppressed=True),
            monitor.Check("venus_containers", False, "Venus unknown", unreachable=True, suppressed=True),
        ]
        self.assertEqual(monitor.process_checks(self.state, checks, 700), [])
        text = monitor.format_status(self.state, checks, 700)
        self.assertIn("Venus connectivity: UNKNOWN (no route)", text)
        self.assertIn("CATS service: UNKNOWN", text)
        self.assertIn("FAIL: VPN timeout", text)
        self.assertIn("UNKNOWN: homepage unknown", text)
        self.assertIn("SUPPRESSED (no route): verdict_collection", text)

    def test_vpn_status_is_silent_even_with_previous_incident(self):
        self.state["incidents"]["old"] = {"active": True, "message": "old incident"}
        checks = [monitor.Check("vpn", False, "VPN timeout", suppressed=True)]
        with patch.object(monitor, "send_telegram", return_value=78) as send, \
                patch.object(monitor, "edit_telegram"):
            self.assertTrue(monitor.publish_status(self.state, checks, 2))
        self.assertTrue(send.call_args.kwargs["silent"])

    def test_direct_route_skips_proxy_and_mesh(self):
        with patch.object(monitor, "http_check") as check, \
                patch.object(monitor, "venus_ssh_accessible", return_value=True) as access:
            result = monitor.vpn_check()
        check.assert_not_called()
        access.assert_called_once_with(direct=True)
        self.assertTrue(result.ok)
        self.assertEqual(monitor.ACTIVE_ROUTE, "direct")

    def test_vpn_check_uses_independent_204_endpoint_after_direct_fails(self):
        with patch.object(monitor, "http_check", return_value=monitor.Check(
                "vpn", True, "VPN/proxy is healthy (HTTP 204)")) as check, \
                patch.object(monitor, "FALLBACK_HOSTS", []), \
                patch.object(monitor, "venus_ssh_accessible", side_effect=[False, True]) as access:
            result = monitor.vpn_check()
        check.assert_called_once_with(
            "vpn", "VPN/proxy", monitor.VPN_CHECK_URL, expected_status=204
        )
        self.assertTrue(result.suppressed)
        self.assertEqual(monitor.ACTIVE_ROUTE, "proxy")
        self.assertEqual(access.call_args_list, [call(direct=True), call()])

    def test_no_route_is_reported_after_alert_delay(self):
        with patch.object(monitor, "http_check", return_value=monitor.Check(
                "vpn", True, "VPN/proxy is healthy (HTTP 204)")), \
                patch.object(monitor, "FALLBACK_HOSTS", []), \
                patch.object(monitor, "venus_ssh_accessible", side_effect=[False, False]):
            result = monitor.vpn_check()
        self.assertFalse(result.ok)
        self.assertFalse(result.suppressed)
        self.assertTrue(result.unreachable)
        self.assertIn("No direct, mesh, or proxy route", result.message)
        self.state["incidents"]["vpn"] = {
            "active": False, "failures": 1, "successes": 0,
            "last_notified": 0, "first_failure": 0,
        }
        notifications = monitor.process_checks(self.state, [result], 700)
        self.assertEqual([item[:2] for item in notifications], [("vpn", "CRITICAL")])

    def test_vpn_check_uses_first_available_mesh_fallback(self):
        with patch.object(monitor, "http_check") as check, \
                patch.object(monitor, "FALLBACK_HOSTS", ["thesun", "blucalc"]), \
                patch.object(monitor, "venus_ssh_accessible", side_effect=[False, False, True]) as access:
            result = monitor.vpn_check()
        check.assert_not_called()
        self.assertTrue(result.ok)
        self.assertEqual(monitor.ACTIVE_ROUTE, "mesh")
        self.assertEqual(monitor.ACTIVE_FALLBACK, "blucalc")
        self.assertIn("using mesh fallback via blucalc", result.message)
        self.assertEqual(access.call_args_list, [
            call(direct=True), call(fallback="thesun"), call(fallback="blucalc"),
        ])

    def test_mesh_failure_falls_back_to_proxy(self):
        with patch.object(monitor, "http_check", return_value=monitor.Check(
                "vpn", True, "VPN/proxy is healthy (HTTP 204)")), \
                patch.object(monitor, "FALLBACK_HOSTS", ["thesun"]), \
                patch.object(monitor, "venus_ssh_accessible", side_effect=[False, False, True]) as access:
            result = monitor.vpn_check()
        self.assertTrue(result.ok)
        self.assertEqual(monitor.ACTIVE_ROUTE, "proxy")
        self.assertIsNone(monitor.ACTIVE_FALLBACK)
        self.assertEqual(access.call_args_list, [
            call(direct=True), call(fallback="thesun"), call(),
        ])

    def test_vpn_check_uses_proxy_when_independent_endpoint_fails(self):
        with patch.object(monitor, "http_check", return_value=monitor.Check(
                "vpn", False, "VPN/proxy check failed", unreachable=True)), \
                patch.object(monitor, "FALLBACK_HOSTS", []), \
                patch.object(monitor, "venus_ssh_accessible", side_effect=[False, True]):
            result = monitor.vpn_check()
        self.assertTrue(result.ok)
        self.assertEqual(monitor.ACTIVE_ROUTE, "proxy")
        self.assertIsNone(monitor.ACTIVE_FALLBACK)
        self.assertIn("using proxy", result.message)

    def test_ssh_failure_with_healthy_web_is_degraded_not_cats_failure(self):
        checks = [
            monitor.Check("web_home", True, "homepage healthy"),
            monitor.Check("web_rank", True, "rank healthy"),
            monitor.Check("venus_containers", False, "SSH timeout", unreachable=True),
        ]
        text = monitor.format_status(self.state, checks, 2)
        self.assertIn("Venus connectivity: DEGRADED (from Mars)", text)
        self.assertIn("CATS service: OK", text)

    def test_http_500_is_confirmed_service_failure(self):
        checks = [
            monitor.Check("web_home", False, "homepage returned HTTP 500"),
            monitor.Check("web_rank", True, "rank healthy"),
            monitor.Check("venus_containers", False, "SSH timeout", unreachable=True),
        ]
        text = monitor.format_status(self.state, checks, 2)
        self.assertIn("Venus connectivity: DEGRADED (from Mars)", text)
        self.assertIn("CATS service: ATTENTION", text)


class VerdictTests(unittest.TestCase):
    def setUp(self):
        self.state = {"incidents": {}, "seen_verdicts": {}}
        monitor.ACTIVE_ROUTE = "direct"
        monitor.ACTIVE_FALLBACK = None
        self.stuck_patcher = patch.object(monitor, "stuck_testing", return_value=[])
        self.stuck_patcher.start()
        self.addCleanup(self.stuck_patcher.stop)

    def event(self, request_id=101, state=1):
        return {
            "id": request_id,
            "state": state,
            "contest_id": 43410,
            "problem_id": 62488,
            "judge": "d948",
            "event_time": "2026-11-24 14:00:00+00",
        }

    def test_uh_and_sv_include_submission_links(self):
        with patch.object(monitor, "recent_verdicts", return_value=[
                self.event(), self.event(102, 16),
        ]):
            uh, _, sv, collection = monitor.verdict_checks(self.state, 1000)
        self.assertFalse(uh.ok)
        self.assertEqual(uh.severity, "critical")
        self.assertFalse(sv.ok)
        self.assertEqual(sv.severity, "warning")
        self.assertIn("https://cats.mesenev.ru/run_details?rid=101;cid=43410", uh.message)
        self.assertIn("https://cats.mesenev.ru/run_details?rid=102;cid=43410", sv.message)
        self.assertIn("d948", uh.message)
        self.assertTrue(collection.ok)

    def test_stuck_testing_is_critical_and_includes_last_activity(self):
        with patch.object(monitor, "recent_verdicts", return_value=[]), \
                patch.object(monitor, "stuck_testing", return_value=[self.event(103, 3)]):
            _, stuck, _, collection = monitor.verdict_checks(self.state, 1000)
        self.assertFalse(stuck.ok)
        self.assertEqual(stuck.severity, "critical")
        self.assertIn("last activity 2026-11-24 14:00:00+00", stuck.message)
        self.assertIn("rid=103;cid=43410", stuck.message)
        self.assertTrue(collection.ok)

    def test_seen_verdict_does_not_alert_twice(self):
        with patch.object(monitor, "recent_verdicts", return_value=[self.event()]):
            first = monitor.verdict_checks(self.state, 1000)[0]
            second = monitor.verdict_checks(self.state, 1600)[0]
        self.assertFalse(first.ok)
        self.assertTrue(second.ok)
        self.assertIn("No new UH verdicts", second.message)

    def test_active_verdict_keeps_link_until_recovery(self):
        with patch.object(monitor, "recent_verdicts", return_value=[self.event()]):
            monitor.verdict_checks(self.state, 1000)
        self.state["incidents"]["judge_uh"] = {
            "active": True,
            "message": monitor.format_verdicts("UH", [self.event()]),
        }
        with patch.object(monitor, "recent_verdicts", return_value=[]):
            check = monitor.verdict_checks(self.state, 1600)[0]
        self.assertTrue(check.ok)
        self.assertIn("rid=101;cid=43410", check.message)

    def test_old_seen_verdict_is_reported_again_after_retention(self):
        event = self.event()
        key = f"101:1:{event['event_time']}"
        self.state["seen_verdicts"][key] = 0
        with patch.object(monitor, "recent_verdicts", return_value=[event]):
            check = monitor.verdict_checks(
                self.state, monitor.VERDICT_SEEN_SECONDS + 1000
            )[0]
        self.assertFalse(check.ok)

    def test_verdict_collection_failure_is_unreachable_warning(self):
        with patch.object(monitor, "recent_verdicts", side_effect=RuntimeError("failed")):
            check = monitor.verdict_checks(self.state, 1000)[0]
        self.assertFalse(check.ok)
        self.assertEqual(check.key, "verdict_collection")
        self.assertEqual(check.severity, "warning")
        self.assertTrue(check.unreachable)

    def test_recent_verdict_command_is_shell_quoted(self):
        result = monitor.subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with patch.object(monitor, "run_command", return_value=result) as command:
            self.assertEqual(monitor.recent_verdicts(), [])
        remote = command.call_args.args[0][-1]
        arguments = monitor.shlex.split(remote)
        self.assertEqual(arguments[:2], ["python3", "-c"])
        self.assertIn("BEGIN READ ONLY", arguments[3])


class CheckTests(unittest.TestCase):
    def setUp(self):
        monitor.ACTIVE_ROUTE = "direct"
        monitor.ACTIVE_FALLBACK = None

    def test_telegram_notification_sound_flags(self):
        with patch.object(monitor, "telegram_request", return_value={"message_id": 1}) as request:
            monitor.send_telegram("routine", silent=True)
            monitor.send_telegram("incident", silent=False)
        self.assertEqual(request.call_args_list[0].args[1]["disable_notification"], "true")
        self.assertEqual(request.call_args_list[1].args[1]["disable_notification"], "false")

    def test_http_500_is_failure(self):
        error = urllib.error.HTTPError("https://example.test", 500, "error", {}, io.BytesIO())
        with patch.object(monitor.urllib.request, "urlopen", side_effect=error), \
                patch.object(monitor.time, "sleep") as sleep:
            check = monitor.http_check("web", "Homepage", "https://example.test")
        self.assertFalse(check.ok)
        self.assertIn("500", check.message)
        self.assertEqual(sleep.call_count, 2)

    def test_transient_http_failure_is_not_a_failed_check(self):
        with patch.object(monitor, "http_check_once", side_effect=[
                monitor.Check("web", False, "timeout"),
                monitor.Check("web", True, "HTTP 200"),
        ]), patch.object(monitor.time, "sleep") as sleep:
            check = monitor.http_check("web", "Homepage", "https://example.test")
        self.assertTrue(check.ok)
        sleep.assert_called_once_with(3)

    def test_proxy_uses_curl_and_parses_response(self):
        result = monitor.subprocess.CompletedProcess(
            [], 0, stdout='{"ok":true}\n200', stderr=""
        )
        with patch.object(monitor, "PROXY", "socks5h://127.0.0.1:1080"), \
                patch.object(monitor, "ACTIVE_ROUTE", "proxy"), \
                patch.object(monitor, "run_command", return_value=result) as command:
            check = monitor.http_check_once(
                "web", "Homepage", "https://example.test", expect_json=True
            )
        self.assertTrue(check.ok)
        self.assertEqual(command.call_args.args[0][7:9], ["--proxy", "socks5h://127.0.0.1:1080"])

    def test_mesh_fallback_runs_http_check_on_fallback_host(self):
        result = monitor.subprocess.CompletedProcess(
            [], 0, stdout='{"ok":true}\n200', stderr=""
        )
        with patch.object(monitor, "PROXY", "socks5h://127.0.0.1:1080"), \
                patch.object(monitor, "ACTIVE_ROUTE", "mesh"), \
                patch.object(monitor, "ACTIVE_FALLBACK", "thesun"), \
                patch.object(monitor, "run_command", return_value=result) as command:
            check = monitor.http_check_once(
                "web", "Homepage", "https://example.test", expect_json=True
            )
        self.assertTrue(check.ok)
        arguments = command.call_args.args[0]
        self.assertEqual(arguments[0], "ssh")
        self.assertIn("thesun", arguments)
        self.assertNotIn("--proxy", monitor.shlex.split(arguments[-1]))

    def test_remote_commands_use_active_mesh_fallback(self):
        result = monitor.subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with patch.object(monitor, "ACTIVE_ROUTE", "mesh"), \
                patch.object(monitor, "ACTIVE_FALLBACK", "blucalc"), \
                patch.object(monitor, "run_command", return_value=result) as command:
            monitor.docker_status(remote=True)
        arguments = command.call_args.args[0]
        self.assertIn("ProxyJump=blucalc", arguments)
        self.assertIn(monitor.DIRECT_SSH_HOST, arguments)

    def test_remote_commands_use_direct_route_first(self):
        result = monitor.subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with patch.object(monitor, "ACTIVE_ROUTE", "direct"), \
                patch.object(monitor, "run_command", return_value=result) as command:
            monitor.docker_status(remote=True)
        arguments = command.call_args.args[0]
        self.assertIn("ProxyCommand=none", arguments)
        self.assertIn(monitor.DIRECT_SSH_HOST, arguments)
        self.assertFalse(any(item.startswith("ProxyJump=") for item in arguments))

    def test_alert_timestamp_uses_vladivostok_time(self):
        self.assertEqual(
            monitor.format_timestamp(0),
            "1970-01-01 10:00:00 VLAT (UTC+10)",
        )

    def test_failure_diagnostics_include_other_current_checks(self):
        failed = monitor.Check("web", False, "homepage timeout")
        healthy = monitor.Check("venus", True, "Venus is accessible; cats-main: Up")
        monitor.add_diagnostics([failed, healthy])
        self.assertEqual(
            failed.message,
            "homepage timeout\n\nCurrent status:\n"
            "FAIL: homepage timeout\n"
            "OK: Venus is accessible; cats-main: Up",
        )
        self.assertEqual(healthy.message, "Venus is accessible; cats-main: Up")

    def test_container_failure_lists_each_component(self):
        result = monitor.subprocess.CompletedProcess([], 0, stdout=(
            "cats-main|Up 2 days\n"
            "cats-database|Up 2 days (healthy)\n"
            "cats-judge|Exited (1) 5 minutes ago\n"
        ), stderr="")
        with patch.object(monitor, "docker_status", return_value=result):
            check = monitor.container_check(remote=True)
        self.assertFalse(check.ok)
        self.assertEqual(
            check.message,
            "Venus is accessible; cats-main: Up 2 days; "
            "cats-database: Up 2 days (healthy); "
            "cats-judge (Fox): Exited (1) 5 minutes ago",
        )

    def test_parse_docker_status(self):
        statuses = monitor.parse_docker_status(
            "cats-main|Up 2 minutes\ncats-database|Up 2 days (healthy)\n"
        )
        self.assertEqual(statuses["cats-main"], "Up 2 minutes")
        self.assertIn("healthy", statuses["cats-database"])

    def test_venus_only_logs_do_not_use_local_docker(self):
        result = monitor.subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with patch.object(monitor, "remote_logs", return_value=result), \
                patch.object(monitor, "run_command") as local_command:
            checks = monitor.log_checks(include_d948=False)
        self.assertEqual(len(checks), 3)
        local_command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
