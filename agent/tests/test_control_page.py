"""What `k1-agent sim` adds to the control page: the scene menu and the AIs that are signed in."""
import json
import urllib.error
import urllib.request

import pytest

pytest.importorskip("mujoco")
pytest.importorskip("PIL")

from k1_agent import accounts  # noqa: E402
from k1_agent.cli import load_config  # noqa: E402
from k1_agent.sim.control_page import add_control  # noqa: E402
from k1_agent.sim.physics import PhysicsSim  # noqa: E402


def test_scene_menu_and_ai(monkeypatch):
    config = load_config(None)
    sim = PhysicsSim(scene="tabletop", page=True, token="sim")
    control = add_control(sim, config)

    def ask(path, data=None, token="sim"):
        request = urllib.request.Request(f"{sim.url}/{path}", None if data is None else json.dumps(data).encode(),
                                         {"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request) as response:
                return json.load(response)
        except urllib.error.HTTPError as e:
            return e.code

    none = {p: {"label": p, "ready": False, "detail": ""} for p in accounts.PROVIDERS}
    monkeypatch.setattr(accounts, "look", lambda config: none)
    with sim:
        assert ask("control-state", token="wrong") == 401 and ask("control-scene", {"scene": "sophia"}, "wrong") == 401
        assert ask("control-scene", {"scene": "sophia"}) == {"ok": True}
        assert ask("control-state")["scene"] == "sophia" and "press_rst" in sim.poses.names()
        assert ask("control-scene", {"scene": "moon"}) == 400
        with control.turn:                                              # an AI is working
            assert ask("control-scene", {"scene": "empty"}) == 400
        control.refresh()
        assert "k1-agent login" in ask("control-state")["ai"] and control.service is None
