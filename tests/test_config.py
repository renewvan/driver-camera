from pathlib import Path

from driver_camera.config import load_config


def test_load_config_defaults() -> None:
    config = load_config()
    assert config.mqtt.port == 1883
    assert config.go2rtc.api_socket == "/run/go2rtc/go2rtc.sock"
    assert config.driver.names == {}


def test_load_config_local_override(tmp_path: Path) -> None:
    local = tmp_path / "config.ini"
    local.write_text("[mqtt]\nhost = 192.168.1.50\n")
    config = load_config(local_path=local)
    assert config.mqtt.host == "192.168.1.50"


def test_camera_names_and_the_rtsp_password_from_the_environment(tmp_path: Path) -> None:
    local = tmp_path / "config.ini"
    local.write_text("[camera.ws01]\nname = Rear camera\n[go2rtc]\nrtsp_password = fromfile\n")
    config = load_config(local_path=local, env={"GO2RTC_RTSP_PASSWORD": "fromenv"})
    assert config.driver.names == {"ws01": "Rear camera"}
    assert config.go2rtc.rtsp_password == "fromenv"
    assert load_config(local_path=local, env={}).go2rtc.rtsp_password == "fromfile"


def test_gp5_ptz_needs_both_host_and_token() -> None:
    config = load_config(env={"GP5_HOST": "192.168.10.118", "GP5_TOKEN": "t"})
    assert config.driver.ptz["gp5"].host == "192.168.10.118"
    assert load_config(env={"GP5_HOST": "192.168.10.118"}).driver.ptz == {}


def test_camera_ip_and_model_from_the_environment() -> None:
    env = {"WS01_HOST": "192.0.2.5", "GP5_HOST": "", "GP5_MODEL": "GP5", "MQTT_HOST": "x"}
    config = load_config(env=env)
    assert config.driver.hosts["ws01"] == "192.0.2.5"
    assert "gp5" not in config.driver.hosts
    assert config.driver.models == {"gp5": "GP5"}
