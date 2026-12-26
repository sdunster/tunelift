from conftest import FakeMusic

from tunelift import cli


def test_whole_flow(phone, tmp_path, monkeypatch, capsys):
    music = FakeMusic(tmp_path)
    monkeypatch.setattr(cli, "MusicApp", lambda: music)
    ws = ["--workspace", str(tmp_path / "ws")]
    assert cli.main(["scan", "-v", "--from-folder", str(phone)]) == 0
    assert "Jóga" in capsys.readouterr().out and not (tmp_path / "ws").exists()
    assert cli.main(["pull", "--from-folder", str(phone), *ws]) == 0
    assert cli.main(["import", "-n", "-v", *ws]) == 0
    assert "nothing was changed" in capsys.readouterr().out and not music.writes
    assert cli.main(["import", *ws]) == 0
    assert "2 new songs" in capsys.readouterr().out
    assert cli.main(["undo", *ws]) == 0 and not music.tracks
    assert cli.main(["undo", *ws]) == 1
