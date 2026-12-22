"""The .env loader used on PythonAnywhere, where ASGI sites have no
environment-variable page."""

import os

from olympus import envfile


def test_parse_skips_comments_and_strips_quotes():
    text = "# note\n\nA=1\nexport B = two \nC=\"three # kept\"\nD='four'\nE=five # dropped\nnot a setting\n"
    assert envfile.parse(text) == {"A": "1", "B": "two", "C": "three # kept", "D": "four", "E": "five"}


def test_load_never_replaces_real_environment(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("OLY_TEST_NEW=from-file\nOLY_TEST_SET=from-file\n")
    monkeypatch.setenv("OLY_TEST_SET", "from-env")
    monkeypatch.delenv("OLY_TEST_NEW", raising=False)
    assert envfile.load([tmp_path / "missing", f]) == f
    assert os.environ["OLY_TEST_NEW"] == "from-file"
    assert os.environ["OLY_TEST_SET"] == "from-env"
    monkeypatch.delenv("OLY_TEST_NEW")


def test_env_file_setting_picks_the_file(tmp_path, monkeypatch):
    f = tmp_path / "olympus.env"
    monkeypatch.setenv("ENV_FILE", str(f))
    assert envfile.candidates() == [f]
    assert envfile.load() is None
