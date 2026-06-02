from duet_eta.config import Settings


def test_defaults():
    s = Settings(duet_api_url="http://duet.local")
    assert s.duet_api_url == "http://duet.local"
    assert s.min_floor_seconds == 30
    assert s.stub_eta_seconds == 600


def test_env_override(monkeypatch):
    monkeypatch.setenv("DUET_API_URL", "http://x")
    monkeypatch.setenv("MIN_FLOOR_SECONDS", "10")
    s = Settings()
    assert s.duet_api_url == "http://x"
    assert s.min_floor_seconds == 10
