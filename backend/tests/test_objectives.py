"""Completion criteria: what gets counted, and what must never break.

The counting rules here are the whole point of the feature - a session
that held the board for one second and one that did the work used to be
indistinguishable - so the interesting cases are the ones where a naive
implementation would be wrong: a result polled twenty times is one
inference, and a board with no criteria must behave exactly as it did
before any of this existed.
"""

from unittest.mock import AsyncMock, MagicMock, patch

from tests.helpers import login, make_admin, register


class _FakeUpstreamResponse:
    def __init__(self, status_code=200, json_data=None, content=b""):
        self.status_code = status_code
        self._json = json_data
        self.content = content
        self.headers = {"content-type": "application/json"}

    def json(self):
        if self._json is None:
            raise ValueError("no json body")
        return self._json


def _mock_httpx_client(fake_response):
    mock_client = MagicMock()
    mock_client.request = AsyncMock(return_value=fake_response)
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=False)
    return mock_client


def _act(client, lab_id, action, *, json_body=None, reply=None):
    """Drive one hardware action through the observing proxy."""
    fake = _FakeUpstreamResponse(json_data=reply if reply is not None else {"error": False})
    with patch(
        "app.routers.hardware_proxy.httpx.AsyncClient", return_value=_mock_httpx_client(fake)
    ):
        if json_body is not None:
            return client.post(f"/hw/{lab_id}/{action}", json=json_body)
        return client.post(f"/hw/{lab_id}/{action}", data={"csrf": "x"})


def _admin_lab(client):
    register(client, "admin", "admin@example.com")
    login(client, "admin")
    make_admin("admin")
    return client.post(
        "/api/labs",
        json={"name": "Arty Z7", "description": "FPGA board", "backend_url": "http://10.30.70.23:5003"},
    ).json()["id"]


def _seed_arty_criteria(client, lab_id):
    client.post(
        "/api/admin/objectives",
        json={
            "lab_id": lab_id,
            "access_type": "demo",
            "key": "inferences",
            "label": "Run at least 3 inferences",
            "metric": "inference_completed",
            "target": 3,
            "order_index": 1,
        },
    )
    client.post(
        "/api/admin/objectives",
        json={
            "lab_id": lab_id,
            "access_type": "demo",
            "key": "own_digits",
            "label": "Two of them on your own digit",
            "metric": "inference_custom_drawing",
            "target": 2,
            "order_index": 2,
        },
    )


def _start_session(client, lab_id, username="student"):
    register(client, username, f"{username}@example.com")
    login(client, username)
    client.post("/api/reservations/access-now", json={"lab_id": lab_id})


def _inference(client, lab_id, *, custom):
    """One full inference cycle, exactly as the lab page performs it."""
    _act(client, lab_id, "send_current_image", json_body={"custom": custom, "image_no": 3})
    _act(client, lab_id, "read_leds", reply={"result_ready": False})
    _act(client, lab_id, "read_leds", reply={"result_ready": True, "digit": 3})


def test_a_polled_result_counts_as_one_inference_not_many(client):
    """The lab page keeps polling read_leds after the answer arrives,
    until the user presses Reset. Counting replies rather than the
    transition would score a single inference dozens of times - which is
    exactly how a one-second session could look complete."""
    lab_id = _admin_lab(client)
    _seed_arty_criteria(client, lab_id)
    _start_session(client, lab_id)

    _act(client, lab_id, "send_current_image", json_body={"custom": False, "image_no": 1})
    _act(client, lab_id, "read_leds", reply={"result_ready": False})
    for _ in range(20):
        _act(client, lab_id, "read_leds", reply={"result_ready": True, "digit": 7})

    progress = client.get("/api/labs/session/progress").json()
    inferences = next(o for o in progress["objectives"] if o["key"] == "inferences")
    assert inferences["current"] == 1
    assert progress["all_required_done"] is False


def test_only_runs_on_a_self_drawn_digit_count_as_custom(client):
    lab_id = _admin_lab(client)
    _seed_arty_criteria(client, lab_id)
    _start_session(client, lab_id)

    _inference(client, lab_id, custom=False)
    _inference(client, lab_id, custom=True)

    progress = client.get("/api/labs/session/progress").json()
    by_key = {o["key"]: o for o in progress["objectives"]}
    assert by_key["inferences"]["current"] == 2
    assert by_key["own_digits"]["current"] == 1


def test_meeting_every_required_criterion_completes_the_session(client):
    lab_id = _admin_lab(client)
    _seed_arty_criteria(client, lab_id)
    _start_session(client, lab_id)

    _inference(client, lab_id, custom=False)
    _inference(client, lab_id, custom=True)
    assert client.get("/api/labs/session/progress").json()["all_required_done"] is False

    _inference(client, lab_id, custom=True)

    progress = client.get("/api/labs/session/progress").json()
    assert progress["all_required_done"] is True
    assert progress["required_done"] == progress["required_total"] == 2
    assert progress["completed_at"] is not None


def test_completion_is_stamped_once_and_survives_more_work(client):
    lab_id = _admin_lab(client)
    _seed_arty_criteria(client, lab_id)
    _start_session(client, lab_id)

    for _ in range(3):
        _inference(client, lab_id, custom=True)
    first = client.get("/api/labs/session/progress").json()["completed_at"]

    _inference(client, lab_id, custom=True)
    assert client.get("/api/labs/session/progress").json()["completed_at"] == first


def test_a_board_with_no_criteria_asks_for_nothing(client):
    """The guarantee that made this safe to ship on a running teaching
    lab: until an admin adds criteria, everything behaves as before."""
    lab_id = _admin_lab(client)
    _start_session(client, lab_id)

    _inference(client, lab_id, custom=False)

    progress = client.get("/api/labs/session/progress").json()
    assert progress["objectives"] == []
    assert progress["required_total"] == 0
    assert progress["all_required_done"] is False


def test_progress_needs_a_live_session(client):
    _admin_lab(client)
    register(client, "student", "student@example.com")
    login(client, "student")
    assert client.get("/api/labs/session/progress").status_code == 404


def test_a_bookkeeping_failure_never_costs_the_user_the_action(client):
    """The action is a real request to real hardware that the student is
    waiting on. Losing a tally is acceptable; losing the click is not."""
    lab_id = _admin_lab(client)
    _seed_arty_criteria(client, lab_id)
    _start_session(client, lab_id)

    with patch("app.services.objectives._apply", side_effect=RuntimeError("boom")):
        response = _act(client, lab_id, "read_leds", reply={"result_ready": True, "digit": 1})

    assert response.status_code == 200
    progress = client.get("/api/labs/session/progress").json()
    assert progress["objectives"][0]["current"] == 0


def test_an_untracked_action_is_forwarded_but_not_recorded(client):
    lab_id = _admin_lab(client)
    _seed_arty_criteria(client, lab_id)
    _start_session(client, lab_id)

    response = _act(client, lab_id, "btn1_on")
    assert response.status_code == 200

    login(client, "admin")
    detail = client.get("/api/admin/usage").json()["rows"][0]
    assert client.get(f"/api/admin/usage/{detail['reservation_id']}").json()["events"] == []


def test_the_usage_log_scores_the_session(client):
    lab_id = _admin_lab(client)
    _seed_arty_criteria(client, lab_id)
    _start_session(client, lab_id)
    _inference(client, lab_id, custom=True)

    login(client, "admin")
    row = client.get("/api/admin/usage").json()["rows"][0]
    assert (row["objectives_done"], row["objectives_total"]) == (0, 2)
    assert row["objectives_complete"] is False

    detail = client.get(f"/api/admin/usage/{row['reservation_id']}").json()
    assert [event["kind"] for event in detail["events"]] == ["send_current_image", "read_leds"]
    assert detail["events"][1]["payload"]["custom"] is True


def test_only_admins_can_edit_criteria(client):
    lab_id = _admin_lab(client)
    register(client, "student", "student@example.com")
    login(client, "student")

    assert client.get("/api/admin/objectives").status_code == 403
    assert (
        client.post(
            "/api/admin/objectives",
            json={
                "lab_id": lab_id,
                "access_type": "demo",
                "key": "k",
                "label": "l",
                "metric": "inference_completed",
                "target": 1,
            },
        ).status_code
        == 403
    )


def test_criteria_crud(client):
    lab_id = _admin_lab(client)
    payload = {
        "lab_id": lab_id,
        "access_type": "demo",
        "key": "inferences",
        "label": "Run at least 5 inferences",
        "metric": "inference_completed",
        "target": 5,
    }
    created = client.post("/api/admin/objectives", json=payload)
    assert created.status_code == 201
    objective_id = created.json()["id"]

    # The same key twice in the same board and mode is the mistake worth
    # catching - it would otherwise show as two identical rows in the lab.
    assert client.post("/api/admin/objectives", json=payload).status_code == 409

    updated = client.patch(f"/api/admin/objectives/{objective_id}", json={"target": 3})
    assert updated.json()["target"] == 3

    listed = client.get("/api/admin/objectives", params={"lab_id": lab_id, "access_type": "demo"})
    assert len(listed.json()) == 1

    assert client.delete(f"/api/admin/objectives/{objective_id}").status_code == 200
    assert client.get("/api/admin/objectives").json() == []


def test_metric_catalogue_is_offered_to_the_admin(client):
    _admin_lab(client)
    metrics = client.get("/api/admin/objective-metrics").json()
    assert {m["metric"] for m in metrics} >= {
        "inference_completed",
        "inference_custom_drawing",
        "bitstream_programmed_ok",
    }
    assert all(m["description"] and m["applies_to"] for m in metrics)
