"""Repo status reporting and the remote-update command queue.

Shares _enrol/_report/_post with test_inventory.py rather than importing
them - this file exercises a genuinely separate concern (repo status +
command lifecycle) and duplicating three small helpers keeps it readable
on its own rather than coupling two test files' internals together.
"""

from datetime import datetime, timedelta

from tests.helpers import login, register


def _enrol(client, name="Shuttle A", role="worker", address="10.30.70.23"):
    response = client.post(
        "/api/admin/fleet/shuttles", json={"name": name, "role": role, "address": address}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return body["shuttle"]["id"], body["token"]


def _report(**overrides):
    report = {
        "schema_version": "0.1",
        "agent_version": "0.1.0",
        "hostname": "docker",
        "scanned_at": "2026-07-29T12:00:00+00:00",
        "devices": [],
        "video": [],
        "warnings": [],
    }
    report.update(overrides)
    return report


def _post(client, token, report):
    return client.post(
        "/api/inventory/report",
        json=report,
        headers={"Authorization": f"Bearer {token}"},
    )


def as_admin(client):
    register(client, "root", "root@example.com")
    login(client, "root")


# ---- reporting repo status ---------------------------------------------


def test_reported_repo_status_shows_up_on_the_shuttle(client):
    as_admin(client)
    shuttle_id, token = _enrol(client)

    resp = _post(
        client,
        token,
        _report(
            repos=[
                {
                    "name": "hardware",
                    "checked_at": "2026-07-29T12:00:00+00:00",
                    "current_commit": "aaa111",
                    "remote_commit": "bbb222",
                    "commits_behind": 2,
                }
            ]
        ),
    )
    assert resp.status_code == 200, resp.text

    shuttles = client.get("/api/admin/fleet/shuttles").json()
    shuttle = next(s for s in shuttles if s["id"] == shuttle_id)
    assert shuttle["repos"] == [
        {
            "name": "hardware",
            "current_commit": "aaa111",
            "remote_commit": "bbb222",
            "commits_behind": 2,
            "error": None,
            "checked_at": "2026-07-29T12:00:00",
            "update_status": None,
            "update_output": None,
            "update_finished_at": None,
        }
    ]


def test_repo_status_is_a_cache_not_a_log(client):
    """A second report for the same repo overwrites, it does not add a row."""
    as_admin(client)
    _, token = _enrol(client)

    _post(client, token, _report(repos=[{"name": "hardware", "checked_at": "2026-07-29T12:00:00+00:00", "commits_behind": 3}]))
    _post(client, token, _report(repos=[{"name": "hardware", "checked_at": "2026-07-29T12:05:00+00:00", "commits_behind": 0}]))

    shuttles = client.get("/api/admin/fleet/shuttles").json()
    repos = shuttles[0]["repos"]
    assert len(repos) == 1
    assert repos[0]["commits_behind"] == 0


def test_a_failed_check_is_reported_as_an_error_not_silently_dropped(client):
    as_admin(client)
    _, token = _enrol(client)

    _post(
        client,
        token,
        _report(repos=[{"name": "hardware", "checked_at": "2026-07-29T12:00:00+00:00", "error": "ssh: connection refused"}]),
    )

    shuttles = client.get("/api/admin/fleet/shuttles").json()
    repo = shuttles[0]["repos"][0]
    assert repo["error"] == "ssh: connection refused"
    assert repo["commits_behind"] is None


def test_an_agent_with_no_configured_repos_reports_none_and_nothing_breaks(client):
    as_admin(client)
    _, token = _enrol(client)

    resp = _post(client, token, _report())  # no "repos" key at all
    assert resp.status_code == 200, resp.text
    assert client.get("/api/admin/fleet/shuttles").json()[0]["repos"] == []


# ---- triggering an update -------------------------------------------------


def test_admin_can_queue_and_the_agent_receives_it_next_report(client):
    as_admin(client)
    shuttle_id, token = _enrol(client)
    _post(client, token, _report(repos=[{"name": "hardware", "checked_at": "2026-07-29T12:00:00+00:00", "commits_behind": 1}]))

    resp = client.post(f"/api/admin/fleet/shuttles/{shuttle_id}/repos/hardware/update")
    assert resp.status_code == 200, resp.text
    assert resp.json()["update_status"] == "pending"

    # The agent's very next report is where the command actually reaches it.
    report_resp = _post(client, token, _report())
    body = report_resp.json()
    assert body["commands"] == [{"id": body["commands"][0]["id"], "repo": "hardware"}]

    # And the Fleet page now shows it as running, not pending - it has
    # been handed to the agent, not merely queued.
    shuttles = client.get("/api/admin/fleet/shuttles").json()
    assert shuttles[0]["repos"][0]["update_status"] == "running"


def test_a_second_update_for_the_same_repo_is_refused_while_one_is_in_flight(client):
    as_admin(client)
    shuttle_id, token = _enrol(client)
    _post(client, token, _report(repos=[{"name": "hardware", "checked_at": "2026-07-29T12:00:00+00:00"}]))

    first = client.post(f"/api/admin/fleet/shuttles/{shuttle_id}/repos/hardware/update")
    assert first.status_code == 200

    second = client.post(f"/api/admin/fleet/shuttles/{shuttle_id}/repos/hardware/update")
    assert second.status_code == 409


def test_update_for_unknown_repo_name_is_404(client):
    as_admin(client)
    shuttle_id, token = _enrol(client)
    _post(client, token, _report(repos=[{"name": "hardware", "checked_at": "2026-07-29T12:00:00+00:00"}]))

    resp = client.post(f"/api/admin/fleet/shuttles/{shuttle_id}/repos/nonexistent/update")
    assert resp.status_code == 404


def test_non_admin_cannot_trigger_an_update(client):
    as_admin(client)
    shuttle_id, token = _enrol(client)
    _post(client, token, _report(repos=[{"name": "hardware", "checked_at": "2026-07-29T12:00:00+00:00"}]))

    client.cookies.clear()
    register(client, "alice", "alice@example.com")
    login(client, "alice")
    resp = client.post(f"/api/admin/fleet/shuttles/{shuttle_id}/repos/hardware/update")
    assert resp.status_code == 403


# ---- the agent reporting a result ----------------------------------------


def test_a_succeeded_result_resolves_the_command(client):
    as_admin(client)
    shuttle_id, token = _enrol(client)
    _post(client, token, _report(repos=[{"name": "hardware", "checked_at": "2026-07-29T12:00:00+00:00", "commits_behind": 1}]))
    client.post(f"/api/admin/fleet/shuttles/{shuttle_id}/repos/hardware/update")
    command_id = _post(client, token, _report()).json()["commands"][0]["id"]

    result_resp = _post(
        client,
        token,
        _report(
            repos=[{"name": "hardware", "checked_at": "2026-07-29T12:10:00+00:00", "commits_behind": 0}],
            update_results=[
                {"name": "hardware", "command_id": command_id, "status": "succeeded", "output_tail": "OK\n", "finished_at": "2026-07-29T12:10:00+00:00"}
            ],
        ),
    )
    assert result_resp.status_code == 200, result_resp.text

    repo = client.get("/api/admin/fleet/shuttles").json()[0]["repos"][0]
    assert repo["update_status"] == "succeeded"
    assert repo["commits_behind"] == 0
    assert repo["update_output"] == "OK\n"

    # And a fresh update can be queued again now that nothing is in flight.
    again = client.post(f"/api/admin/fleet/shuttles/{shuttle_id}/repos/hardware/update")
    assert again.status_code == 200


def test_a_failed_result_is_reported_and_unblocks_retrying(client):
    as_admin(client)
    shuttle_id, token = _enrol(client)
    _post(client, token, _report(repos=[{"name": "hardware", "checked_at": "2026-07-29T12:00:00+00:00"}]))
    client.post(f"/api/admin/fleet/shuttles/{shuttle_id}/repos/hardware/update")
    command_id = _post(client, token, _report()).json()["commands"][0]["id"]

    _post(
        client,
        token,
        _report(
            update_results=[
                {"name": "hardware", "command_id": command_id, "status": "failed", "output_tail": "git pull failed\n", "finished_at": "2026-07-29T12:05:00+00:00"}
            ]
        ),
    )

    repo = client.get("/api/admin/fleet/shuttles").json()[0]["repos"][0]
    assert repo["update_status"] == "failed"
    # The reason it failed has to travel with the failure: a red badge an
    # admin cannot click through to the actual output is the dead end
    # this feature exists to remove.
    assert repo["update_output"] == "git pull failed\n"
    assert repo["update_finished_at"] is not None

    retry = client.post(f"/api/admin/fleet/shuttles/{shuttle_id}/repos/hardware/update")
    assert retry.status_code == 200


def test_a_result_for_a_foreign_shuttles_command_is_ignored_not_applied(client):
    """A command_id is only ever meaningful scoped to the shuttle that
    owns it - a report must never resolve someone else's row."""
    as_admin(client)
    shuttle_a, token_a = _enrol(client, name="Shuttle A")
    shuttle_b, token_b = _enrol(client, name="Shuttle B")
    _post(client, token_a, _report(repos=[{"name": "hardware", "checked_at": "2026-07-29T12:00:00+00:00"}]))
    _post(client, token_b, _report(repos=[{"name": "hardware", "checked_at": "2026-07-29T12:00:00+00:00"}]))

    client.post(f"/api/admin/fleet/shuttles/{shuttle_a}/repos/hardware/update")
    command_id = _post(client, token_a, _report()).json()["commands"][0]["id"]

    # Shuttle B claims to have resolved shuttle A's command.
    resp = _post(
        client,
        token_b,
        _report(update_results=[{"name": "hardware", "command_id": command_id, "status": "succeeded", "finished_at": "2026-07-29T12:05:00+00:00"}]),
    )
    assert resp.status_code == 200  # rejected quietly, not a 500

    # Shuttle A's command is untouched - still running.
    shuttle_a_repo = next(s for s in client.get("/api/admin/fleet/shuttles").json() if s["id"] == shuttle_a)["repos"][0]
    assert shuttle_a_repo["update_status"] == "running"


def test_a_stale_running_command_is_surfaced_as_failed(client):
    """If an agent never reports back (crashed mid-update, went offline),
    a command must not spin as 'running' forever - past a timeout it is
    shown as failed so an admin can retry."""
    as_admin(client)
    shuttle_id, token = _enrol(client)
    _post(client, token, _report(repos=[{"name": "hardware", "checked_at": "2026-07-29T12:00:00+00:00"}]))
    client.post(f"/api/admin/fleet/shuttles/{shuttle_id}/repos/hardware/update")
    _post(client, token, _report())  # flips it to 'running'

    from app.database import SessionLocal
    from app.models import ShuttleUpdateCommand

    db = SessionLocal()
    try:
        command = db.query(ShuttleUpdateCommand).filter_by(shuttle_id=shuttle_id).one()
        command.sent_at = datetime.utcnow() - timedelta(minutes=45)
        db.commit()
    finally:
        db.close()

    repo = client.get("/api/admin/fleet/shuttles").json()[0]["repos"][0]
    assert repo["update_status"] == "failed"
    # Nothing ever came back, so there is no real output - the dialog
    # gets an explanation of the timeout instead of an empty log.
    assert "minutes" in repo["update_output"]

    # And being stale unblocks a fresh attempt, same as a real failure would.
    retry = client.post(f"/api/admin/fleet/shuttles/{shuttle_id}/repos/hardware/update")
    assert retry.status_code == 200
