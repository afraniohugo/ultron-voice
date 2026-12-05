import pytest
from ultron_voice import gameguard as g
@pytest.mark.skipif(g.os.name!="nt",reason="native Windows branch")
def test_failed_snapshot_blocks_voice(monkeypatch):
    def fail():raise OSError("unavailable")
    monkeypatch.setattr(g,"_windows_game_active",fail)
    assert g.game_active() is True
@pytest.mark.skipif(g.os.name!="nt",reason="native Windows branch")
@pytest.mark.parametrize("active",[True,False])
def test_native_result_is_preserved(monkeypatch,active):
    monkeypatch.setattr(g,"_windows_game_active",lambda:active)
    assert g.game_active() is active
