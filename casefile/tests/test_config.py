"""Settings: secrets handling."""

from casefile.config import Settings, get_settings


def test_blank_secrets_are_unset(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "  ")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    s = Settings()
    assert s.hf_token is None
    assert s.openrouter_api_key is None


def test_real_secrets_never_reach_tests():
    # conftest blanks them even when the developer's .env has real values.
    s = get_settings()
    assert s.hf_token is None
    assert s.openrouter_api_key is None


def test_secret_is_masked_in_repr(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_not_a_real_token")
    s = Settings()
    assert s.hf_token is not None
    assert "hf_not_a_real_token" not in repr(s)
    assert s.hf_token.get_secret_value() == "hf_not_a_real_token"
