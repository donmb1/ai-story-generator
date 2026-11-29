import os
import tempfile

os.environ["STORY_PROVIDER"] = "fake"
os.environ["DEVICE_TOKEN"] = "test-token"
os.environ["DATA_DIR"] = tempfile.mkdtemp()

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import screens  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)
AUTH = {"Authorization": "Bearer test-token"}


def center(state_token: str, action: str) -> tuple[int, int]:
    for w in screens.layout(screens.decode(state_token)):
        if w.action == action:
            return w.x + w.w // 2, w.y + w.h // 2
    raise AssertionError(f"action {action} not on screen")


def tap(state: str, action: str) -> str:
    x, y = center(state, action)
    r = client.get("/k/tap", params={"s": state, "x": x, "y": y}, headers=AUTH)
    assert r.status_code == 200
    return r.text.strip()


def test_auth_required():
    assert client.get("/k/start").status_code == 401
    assert client.get("/k/start", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/k/start", params={"t": "test-token"}).status_code == 200
    assert client.get("/health").status_code == 200


def test_full_wizard_to_story():
    cmd, state = client.get("/k/start", headers=AUTH).text.split()
    assert cmd == "ui"
    assert client.get("/k/screen.png", params={"s": state}, headers=AUTH).content[:4] == b"\x89PNG"

    cmd, state = tap(state, "wiz").split()
    # Kindergeschichte -> Altersschritt muss erscheinen
    cmd, state = tap(state, "opt:kinder").split()
    assert screens.wizard.next_step(screens.decode(state)["sel"]).id == "alter"
    cmd, state = tap(state, "opt:6-8").split()
    cmd, state = tap(state, "opt:kurz").split()
    # Themenliste hat mehrere Seiten
    cmd, state = tap(state, "pg:1").split()
    assert screens.decode(state)["p"] == 1
    # "Zufällig" gibt es nur einmal: ganz vorn auf Seite 1
    assert "rnd" not in [w.action for w in screens.layout(screens.decode(state))]
    cmd, state = tap(state, "pg:0").split()
    assert [w.action for w in screens.layout(screens.decode(state)) if w.kind == "button"][0] == "rnd"
    while screens.decode(state)["v"] == "step":
        step = screens.wizard.next_step(screens.decode(state)["sel"])
        cmd, state = tap(state, "done" if step.multi else "rnd").split()
    assert screens.decode(state)["v"] == "summary"

    cmd, loading = tap(state, "gen").split()
    assert cmd == "gen"
    assert client.get("/k/screen.png", params={"s": loading}, headers=AUTH).status_code == 200

    r = client.get("/k/generate", params={"s": loading}, headers=AUTH)
    cmd, story_id, pages, page = r.text.split()
    assert cmd == "read" and int(pages) >= 1 and page == "1"
    for n in range(1, int(pages) + 1):
        png = client.get(f"/k/story/{story_id}/{n}.png", headers=AUTH)
        assert png.status_code == 200 and png.content[:4] == b"\x89PNG"
    assert client.get(f"/k/story/{story_id}/{int(pages) + 1}.png", headers=AUTH).status_code == 404

    cmd, menu = client.get("/k/menu", params={"id": story_id, "pg": 2}, headers=AUTH).text.split()
    assert tap(menu, "resume") == f"read {story_id} {pages} 2"


def _until(step_id: str) -> str:
    """Zustand mit zufälliger Auswahl bis kurz vor step_id."""
    sel = []
    while (step := screens.wizard.next_step(sel)).id != step_id:
        sel.append([step.id, step.random_value(screens.random.Random(1))])
    return screens.encode({"v": "step", "sel": sel})


def test_sandmann_is_hero():
    state = _until("held")
    cmd, state = tap(state, "opt:sandmann").split()
    sel = screens.decode(state)["sel"]
    assert sel[-1] == ["held", "sandmann"]
    assert "Sandmännchen" in screens.wizard.build_prompt(sel + [["neben", ""]])


def test_side_characters_multi_select():
    state = _until("neben")
    cmd, state = tap(state, "tog:drache").split()
    cmd, state = tap(state, "tog:fee").split()
    cmd, state = tap(state, "tog:drache").split()  # wieder abwählen
    cmd, state = tap(state, "tog:name:0").split()
    assert screens.decode(state)["pick"] == ["fee", "name:0"]
    cmd, state = tap(state, "done").split()
    sel = screens.decode(state)["sel"]
    assert sel[-1] == ["neben", "fee+name:0"]
    prompt = screens.wizard.build_prompt(sel)
    assert "Nebenfiguren: eine Fee, ein Kind namens Emma" in prompt
    assert ("Neben", "Fee, Emma") in screens.wizard.labels(sel)


def test_side_characters_limit_and_none():
    state = _until("neben")
    for opt in ("drache", "fee", "zauberer"):
        cmd, state = tap(state, f"tog:{opt}").split()
    assert tap(state, "tog:roboter") == "none"  # Maximum 3
    cmd, state = tap(_until("neben"), "done").split()
    sel = screens.decode(state)["sel"]
    assert sel[-1] == ["neben", ""]
    assert "Nebenfiguren" not in screens.wizard.build_prompt(sel)


def test_side_characters_tampering_rejected():
    sel = screens.decode(_until("neben"))["sel"]
    assert screens.decode(screens.encode({"v": "step", "sel": sel, "pick": ["hacker"]})) == {"v": "home"}
    with pytest.raises(ValueError):
        screens.wizard.validate(sel + [["neben", "fee+fee"]])
    with pytest.raises(ValueError):
        screens.wizard.validate(sel + [["neben", "fee+drache+zauberer+roboter"]])


def test_old_story_selection_upgraded():
    sel = screens.wizard.randomize()
    old = [x for x in sel if x[0] != "neben"]
    assert screens.wizard.upgrade(old) == [x if x[0] != "neben" else ["neben", ""] for x in sel]
    # früher gab es das Alter nur bei Kindergeschichten
    old = [x for x in sel if x[0] != "alter"]
    assert ["alter", "6-8"] in screens.wizard.upgrade(old)


def test_age_is_asked_for_every_genre():
    wz = screens.wizard
    for genre in wz.step("genre").options:
        assert wz.next_step([["genre", genre.id]]).id == "alter"
    assert wz.is_kids(wz.randomize([["genre", "krimi"]]))


def test_option_lists():
    wz = screens.wizard
    ids = lambda step: [o.id for o in wz.step(step).options]  # noqa: E731
    assert not {"fabel", "humor", "grusel"} & set(ids("genre"))
    assert "grusel" in ids("stimmung") and "lustig" in ids("stimmung")
    assert {"reiterhof", "unterwasser", "waldtiere"} <= set(ids("thema")[:12])
    assert {"prinzessin", "meerjungfrau", "loewe"} <= set(ids("held"))
    assert not [i for i in ids("held") if i.startswith("name:") or i == "frei"]


def test_prompt_variety():
    wz = screens.wizard
    sel = wz.upgrade([["genre", "gutenacht"], ["alter", "6-8"], ["laenge", "kurz"], ["thema", "einhoerner"],
                      ["held", "sandmann"], ["stimmung", "ruhig"], ["botschaft", "keine"]])
    plain = wz.build_prompt(sel)
    assert plain == wz.build_prompt(sel)  # ohne rng deterministisch
    prompts = {wz.build_prompt(sel, screens.random.Random(i), ["Der Schlafsand und das kitzlige Einhorn"]) for i in range(8)}
    assert len(prompts) == 8
    for p in prompts:
        assert p.startswith(plain)
        assert p.count("Möglicher Ansatz") == 1 and "Der Schlafsand geht NICHT aus" in p
        assert "Der Schlafsand und das kitzlige Einhorn" in p
    assert "Handlungsmuster:" in wz.build_prompt(wz.upgrade([x if x[0] not in ("thema", "held") else
                                                             [x[0], {"thema": "piraten", "held": "junge"}[x[0]]]
                                                             for x in sel]), screens.random.Random(1))


def test_back_from_first_step_goes_home():
    state = screens.encode({"v": "step", "sel": []})
    cmd, new = tap(state, "back").split()
    assert screens.decode(new)["v"] == "home"


def test_tampered_state_falls_back_home():
    bad = screens.encode({"v": "summary", "sel": [["genre", "hacker"]]})
    assert screens.decode(bad) == {"v": "home"}
    assert screens.decode("%%%") == {"v": "home"}


def test_miss_returns_none():
    state = screens.encode({"v": "home"})
    r = client.get("/k/tap", params={"s": state, "x": 5, "y": 5}, headers=AUTH)
    assert r.text.strip() == "none"


def test_json_api():
    r = client.post("/story", json={"selections": {"genre": "krimi", "laenge": "kurz"}}, headers=AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] and body["story"] and body["model"] == "fake"
    assert client.post("/story", json={"selections": {"genre": "gibtsnicht"}}, headers=AUTH).status_code == 422
    assert client.post("/story", json={"prompt": "x" * 400}, headers=AUTH).status_code == 422
    r = client.post("/story", json={"prompt": "Ein Detektiv auf dem Mond", "length": "short"}, headers=AUTH)
    assert r.status_code == 200


def test_config():
    r = client.get("/config", headers=AUTH)
    ids = [s["id"] for s in r.json()["steps"]]
    assert ids[0] == "genre" and "thema" in ids
