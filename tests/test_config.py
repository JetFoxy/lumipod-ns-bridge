import pytest

from lumipod2ns.config import Config, load_config


def test_defaults_apply(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LUMIPOD2NS_LUMIPOD_PASSWORD", "pw")
    cfg = load_config(None)
    assert isinstance(cfg, Config)
    assert cfg.poll_interval_sec == 300
    assert cfg.backfill_days == 14
    assert cfg.upload_glucose is True
    assert cfg.state_path == "state.json"
    assert cfg.lumipod_username == ""
    assert cfg.ns_url == ""
    assert cfg.ns_secret == ""


def test_toml_overrides_defaults(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text(
        '[lumipod2ns]\n'
        'lumipod_username = "user@example.invalid"\n'
        'lumipod_password = "pw"\n'
        'ns_url = "https://ns.example.invalid"\n'
        'ns_secret = "secret"\n'
        'poll_interval_sec = 120\n'
        'backfill_days = 3\n'
        'upload_glucose = false\n'
        'state_path = "/var/lib/lumipod/state.json"\n'
    )
    cfg = load_config(str(f))
    assert cfg.lumipod_username == "user@example.invalid"
    assert cfg.lumipod_password == "pw"
    assert cfg.ns_url == "https://ns.example.invalid"
    assert cfg.ns_secret == "secret"
    assert cfg.poll_interval_sec == 120
    assert cfg.backfill_days == 3
    assert cfg.upload_glucose is False
    assert cfg.state_path == "/var/lib/lumipod/state.json"


def test_env_overrides_toml(tmp_path, monkeypatch):
    f = tmp_path / "c.toml"
    f.write_text('[lumipod2ns]\nlumipod_username = "u"\nns_url = "https://x.example"\n')
    monkeypatch.setenv("LUMIPOD2NS_NS_SECRET", "s3cret")
    monkeypatch.setenv("LUMIPOD2NS_LUMIPOD_PASSWORD", "pw")
    cfg = load_config(str(f))
    assert cfg.ns_url == "https://x.example" and cfg.ns_secret == "s3cret"


def test_env_overrides_typed_fields(tmp_path, monkeypatch):
    f = tmp_path / "c.toml"
    f.write_text(
        '[lumipod2ns]\n'
        'lumipod_password = "pw"\n'
        'poll_interval_sec = 300\n'
        'backfill_days = 14\n'
        'upload_glucose = true\n'
    )
    monkeypatch.setenv("LUMIPOD2NS_POLL_INTERVAL_SEC", "60")
    monkeypatch.setenv("LUMIPOD2NS_BACKFILL_DAYS", "0")
    monkeypatch.setenv("LUMIPOD2NS_UPLOAD_GLUCOSE", "false")
    monkeypatch.setenv("LUMIPOD2NS_STATE_PATH", "/tmp/state.json")
    cfg = load_config(str(f))
    assert cfg.poll_interval_sec == 60
    assert cfg.backfill_days == 0
    assert cfg.upload_glucose is False
    assert cfg.state_path == "/tmp/state.json"


def test_missing_password_raises(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text('[lumipod2ns]\nlumipod_username = "u"\nns_url = "https://x.example"\n')
    with pytest.raises(ValueError):
        load_config(str(f))


def test_missing_password_without_file_raises(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError):
        load_config(None)


def test_invalid_bool_env_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("LUMIPOD2NS_LUMIPOD_PASSWORD", "pw")
    monkeypatch.setenv("LUMIPOD2NS_UPLOAD_GLUCOSE", "maybe")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError):
        load_config(None)


def test_invalid_int_env_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("LUMIPOD2NS_LUMIPOD_PASSWORD", "pw")
    monkeypatch.setenv("LUMIPOD2NS_POLL_INTERVAL_SEC", "soon")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError):
        load_config(None)


def test_explicit_missing_path_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_config(str(tmp_path / "nope.toml"))


def test_password_not_in_repr():
    cfg = Config(lumipod_password="pw", ns_secret="secret")
    assert "pw" not in repr(cfg)
    assert "secret" not in repr(cfg)
