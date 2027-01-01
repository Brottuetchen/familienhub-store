import pytest


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    from app.config import settings

    for key in ("BABYPHON_SWITCH", "BABYPHON_STREAM_URL", "BABYPHON_SOUND_URL",
                "BABYPHON_STREAM_USER", "BABYPHON_STREAM_PASSWORD", "BABYPHON_CAMERA"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(settings, "homeassistant_url", "http://ha.test:8123/")
    monkeypatch.setattr(settings, "homeassistant_token", "ha-token")
