import json

from conftest import FakeMusic

from tunelift import api


def run(capsys, *args):
    code = api.main([str(a) for a in args])
    return code, [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_whole_flow(phone, tmp_path, monkeypatch, capsys):
    music, root = FakeMusic(tmp_path), tmp_path / "TuneLift"
    monkeypatch.setattr(api, "MusicApp", lambda: music)
    monkeypatch.setattr(api, "DEFAULT_ROOT", root)
    ws = root / "Phone"
    assert run(capsys, "history")[1] == [{"event": "history"}]
    code, out = run(capsys, "pull", "--from-folder", phone, "--workspace", ws)
    assert code == 0 and (out[-1]["event"], out[-1]["ready"], out[-1]["protected"]) == ("pulled", 2, 2)
    code, out = run(capsys, "plan", "--workspace", ws, "--library", tmp_path / "Other.musiclibrary")
    assert code == 1 and out[-1]["code"] == "library"
    target = ("--workspace", ws, "--library", music.lib_path)
    assert run(capsys, "plan", *target)[1][-1]["add"] == 2 and not music.writes
    code, out = run(capsys, "import", *target)
    assert code == 0 and (out[-1]["added"], out[-1]["problems"]) == (2, [])
    assert run(capsys, "history")[1][0]["undo"]["songs"] == 2
    assert run(capsys, "import", *target)[0] == 1
    code, out = run(capsys, "undo")
    assert code == 0 and out[-1]["songs"] == 2 and not music.tracks
    assert run(capsys, "history")[1] == [{"event": "history"}]


def test_unexpected_errors_are_reported(monkeypatch, capsys):
    monkeypatch.setattr(api, "_undoable", lambda: 1 / 0)
    code, out = run(capsys, "undo")
    assert code == 1 and out[-1]["code"] == "unexpected"
