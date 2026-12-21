import json

import pytest

from ultron_voice.settings import VoiceSettings, load_settings


def test_roundtrip_and_unknown_keys(tmp_path):
    path = tmp_path / "settings.json"
    settings = VoiceSettings(input_device="F11", output_device="Alto-falantes",
                             voice="Microsoft Maria Desktop", continuous=True)
    settings.save(path)
    path.write_text(json.dumps({**json.loads(path.read_text()), "legacy": 1}))
    loaded = load_settings(path)
    assert loaded.input_device == "F11" and loaded.continuous is True


def test_corrupt_or_invalid_file_falls_back_to_defaults(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{not json")
    assert load_settings(path) == VoiceSettings()
    path.write_text(json.dumps({"input_device": 123}))
    assert load_settings(path) == VoiceSettings()
    path.write_text(json.dumps({"continuous": "yes"}))
    assert load_settings(path) == VoiceSettings()


def test_invalid_value_is_rejected_on_save(tmp_path):
    with pytest.raises(ValueError, match="INVALID_VALUE"):
        VoiceSettings(wake_word="x" * 300).save(tmp_path / "s.json")


def test_missing_file_is_default():
    assert load_settings("Z:\\inexistente\\settings.json") == VoiceSettings()
