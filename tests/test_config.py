from core.config_manager import ConfigManager


def test_defaults_fill_paths(tmp_path):
    config = ConfigManager(tmp_path).load()
    assert config.paths["watch_dir"]
    assert config.paths["uploaded_dir"]
    assert config.paths["failed_dir"]
    assert config.settings["dry_run"] is True
    assert config.settings["headless_browser"] is False
    assert "eporner" in config.platforms
    assert config.naming["strip_time"] is True
    # Perfil de navegador propio, dentro de los datos del programa.
    assert config.platforms["eporner"]["user_data_dir"] == str(tmp_path / "browser-profile")


def test_browser_profile_can_be_changed(tmp_path):
    config = ConfigManager(tmp_path).load()
    config.update({"platforms": {"eporner": {"user_data_dir": str(tmp_path / "otro-perfil")}}})
    assert config.platforms["eporner"]["user_data_dir"] == str(tmp_path / "otro-perfil")
    assert config.platforms["xvideos"]["user_data_dir"] == str(tmp_path / "browser-profile")


def test_save_and_reload(tmp_path):
    config = ConfigManager(tmp_path).load()
    config.update({"paths": {"watch_dir": str(tmp_path / "origen")}})
    assert (tmp_path / "config.yaml").is_file()
    again = ConfigManager(tmp_path).load()
    assert again.paths["watch_dir"] == str(tmp_path / "origen")


def test_empty_path_uses_system_default(tmp_path):
    config = ConfigManager(tmp_path).load()
    default = config.paths["watch_dir"]
    config.update({"paths": {"watch_dir": ""}})
    assert config.paths["watch_dir"] == default


def test_enabled_targets(tmp_path):
    config = ConfigManager(tmp_path).load()
    assert config.enabled_targets() == []
    config.update({"platforms": {"xvideos": {"enabled": True}}})
    assert config.enabled_targets() == ["xvideos"]
