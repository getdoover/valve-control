"""Automatic input addresses and the io_points tag."""

from conftest import APP_KEY
from test_application import make_app, message, tags

from valve_control import model
from valve_control.model import Status, build_valve, build_valves

AUTO_GATE = {"name": "Flood Gate 1", "target": "flood_gate_1", "mode": "Timed"}


# ------------------------------------------------------------------ resolution


def test_blank_path_resolves_to_automatic_address():
    assert model.resolve_path("", "valve_control_1", "flood_gate_1") == (
        "$io_state.valve_control_1.flood_gate_1",
        True,
    )
    assert model.resolve_path("   ", "k", "p") == ("$io_state.k.p", True)
    assert model.resolve_path(None, "k", "p") == ("$io_state.k.p", True)


def test_explicit_path_wins():
    assert model.resolve_path(" $io_state.valve_1 ", "k", "p") == (
        "$io_state.valve_1",
        False,
    )
    assert model.resolve_path("$on_dm_event.x", "k", "p") == ("$on_dm_event.x", False)


def test_no_automatic_address_without_app_key_or_point_id():
    assert model.resolve_path("", None, "p") == (None, True)
    assert model.resolve_path("", "k", "") == (None, True)


def test_valve_paths_resolve_per_point():
    v = build_valve(0, dict(AUTO_GATE), set(), app_key="valve_control_1")
    assert v.state_path == ("io_state", ["valve_control_1", "flood_gate_1"])
    assert v.position_path == (
        "io_state",
        ["valve_control_1", "flood_gate_1_position"],
    )
    assert v.state_auto and v.position_auto
    assert v.config_errors == []

    explicit = build_valve(
        0,
        {**AUTO_GATE, "state_path": "$io_state.gate", "position_path": "$x.pos"},
        set(),
        app_key="valve_control_1",
    )
    assert explicit.state_path == ("io_state", ["gate"])
    assert explicit.position_path == ("x", ["pos"])
    assert not explicit.state_auto and not explicit.position_auto


def test_no_target_means_no_automatic_address():
    v = build_valve(0, {"name": "Gate", "target": ""}, set(), app_key="k")
    assert v.state_path is None and v.position_path is None
    assert any("target" in e for e in v.config_errors)


def test_repeated_target_is_flagged():
    a, b = build_valves([dict(AUTO_GATE), dict(AUTO_GATE)], "k")
    assert a.config_errors == []
    assert any("already used" in e for e in b.config_errors)


# ------------------------------------------------------------------ point list


def test_io_points_outputs_then_inputs_in_config_order():
    valves = build_valves(
        [
            dict(AUTO_GATE),
            {
                "name": "Valve 3",
                "target": "valve_3",
                "state_path": "$io_state.valve_3",
            },
        ],
        "valve_control_1",
    )
    assert model.io_points(valves) == {
        "version": 1,
        "points": [
            {
                "id": "flood_gate_1",
                "label": "Flood Gate 1",
                "kind": "output",
                "path": "$io_state.valve_control_1.flood_gate_1",
                "auto": True,
            },
            {
                "id": "valve_3",
                "label": "Valve 3",
                "kind": "output",
                "path": "$io_state.valve_3",
                "auto": False,
            },
            {
                "id": "flood_gate_1_position",
                "label": "Flood Gate 1 position",
                "kind": "input",
                "path": "$io_state.valve_control_1.flood_gate_1_position",
                "auto": True,
            },
            {
                "id": "valve_3_position",
                "label": "Valve 3 position",
                "kind": "input",
                "path": "$io_state.valve_control_1.valve_3_position",
                "auto": True,
            },
        ],
    }


def test_io_points_skips_valves_without_a_target_and_repeats():
    valves = build_valves(
        [dict(AUTO_GATE), {"name": "Nameless", "target": ""}, dict(AUTO_GATE)], "k"
    )
    ids = [p["id"] for p in model.io_points(valves)["points"]]
    assert ids == ["flood_gate_1", "flood_gate_1_position"]


# ------------------------------------------------------------------ reading


def test_nested_automatic_address_is_read():
    v = build_valve(0, dict(AUTO_GATE), set(), app_key="k")
    s = Status()
    r = model.read_message(v, s, "io_state", {"k": {"flood_gate_1": 1}})
    assert r.is_open is True and s.state_seen and not s.position_seen
    r = model.read_message(v, s, "io_state", {"other": {"flood_gate_1": 0}})
    assert not r.found


def test_automatic_position_hidden_until_a_value_arrives():
    v = build_valve(0, dict(AUTO_GATE), set(), app_key="k")
    s = Status()
    assert model.position_hidden(v, s)
    model.read_message(v, s, "io_state", {"k": {"flood_gate_1": 1}})
    assert model.position_hidden(v, s)
    # Even a value that isn't a number counts as having arrived (shown as faulted).
    model.read_message(v, s, "io_state", {"k": {"flood_gate_1_position": "err"}})
    assert s.position_seen and not model.position_hidden(v, s)


def test_explicit_position_always_shown():
    v = build_valve(0, {**AUTO_GATE, "position_path": "$io_state.pos"}, set(), "k")
    assert not model.position_hidden(v, Status())


def test_position_drives_state_only_until_the_state_input_reports():
    v = build_valve(0, dict(AUTO_GATE), set(), app_key="k")
    s = Status()
    r = model.read_message(v, s, "io_state", {"k": {"flood_gate_1_position": 40}})
    assert r.is_open is True and r.position == 40
    model.read_message(v, s, "io_state", {"k": {"flood_gate_1": 0}})
    r = model.read_message(v, s, "io_state", {"k": {"flood_gate_1_position": 40}})
    assert r.is_open is None


# ------------------------------------------------------------------ the app


async def test_app_reads_nested_automatic_address(monkeypatch):
    app = await make_app(monkeypatch, valves=[dict(AUTO_GATE)])
    await app.on_message_create(
        message("io_state", {APP_KEY: {"flood_gate_1": True, "unrelated": 3}})
    )
    t = tags(app)
    assert t["flood_gate_1_state"] == "open"
    assert app.tags.get("flood_gate_1_position_hidden").value is True
    await app.on_message_create(
        message("io_state", {APP_KEY: {"flood_gate_1_position": 100}})
    )
    assert t["flood_gate_1_position"] == 100
    assert t["flood_gate_1_position_hidden"] is False


async def test_position_element_is_hidden_by_its_tag(monkeypatch):
    app = await make_app(monkeypatch, valves=[dict(AUTO_GATE)])
    panel = app.ui.to_schema()["children"]["flood_gate_1__panel"]["children"]
    assert "flood_gate_1_position_hidden" in repr(panel["flood_gate_1__position"])


async def test_io_points_tag_on_deployment_and_schedule(monkeypatch):
    app = await make_app(monkeypatch, valves=[dict(AUTO_GATE)])
    await app.on_deployment(None)
    points = tags(app)["io_points"]
    assert points["version"] == 1
    assert [p["id"] for p in points["points"]] == [
        "flood_gate_1",
        "flood_gate_1_position",
    ]
    assert points["points"][0]["path"] == f"$io_state.{APP_KEY}.flood_gate_1"

    writes = []
    orig = app.tag_manager.set_tag

    async def counting(key, value, **kw):
        writes.append(key)
        await orig(key, value, **kw)

    app.tag_manager.set_tag = counting
    await app.on_schedule(None)
    assert "io_points" not in writes  # unchanged, so not written again
