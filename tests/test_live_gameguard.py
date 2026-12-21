import pytest
from ultron_voice import gameguard as g
@pytest.mark.skipif(g.os.name!="nt",reason="native Windows branch")
def test_failed_snapshot_blocks_voice(monkeypatch):
    monkeypatch.setattr(g,"_shared_clear",lambda:True)
    def fail():raise OSError("unavailable")
    monkeypatch.setattr(g,"_windows_game_active",fail)
    assert g.game_active() is True
@pytest.mark.skipif(g.os.name!="nt",reason="native Windows branch")
@pytest.mark.parametrize("active",[True,False])
def test_native_result_is_preserved(monkeypatch,active):
    monkeypatch.setattr(g,"_shared_clear",lambda:True)
    monkeypatch.setattr(g,"_windows_game_active",lambda:active)
    assert g.game_active() is active

def test_shared_hold_heartbeat_and_full_game_names(monkeypatch,tmp_path):
    import datetime,json
    monkeypatch.setattr(g,"GUARD_ROOT",tmp_path)
    now=1000
    state={"heartbeat_utc":datetime.datetime.fromtimestamp(now,datetime.timezone.utc).isoformat(),
           "game_detected":False,"pre_game_active":False,"mode":"normal","desired_mode":"normal"}
    def write(s,m="normal"):
        (tmp_path/"game_guard_state.json").write_text(json.dumps(s))
        (tmp_path/"mode.json").write_text(json.dumps({"mode":m}))
    write(state)
    assert g._shared_clear(now)
    assert not g._shared_clear(now+41)
    assert not g._shared_clear(now-1)
    for changed in ({"game_detected":True},{"pre_game_active":True},{"desired_mode":"gamer"},{"mode":"gamer"},{"heartbeat_utc":"invalid"}):
        write({**state,**changed});assert not g._shared_clear(now)
    write(state,"paused");assert not g._shared_clear(now)
    (tmp_path/"mode.json").unlink();assert not g._shared_clear(now)
    assert {"blackops7.exe","codhq.exe","gameoverlayui.exe","helldivers2.exe"}<=g._GAME_NAMES

@pytest.mark.skipif(g.os.name!="nt",reason="native Windows branch")
def test_shared_hold_never_calls_native_scan(monkeypatch):
    monkeypatch.setattr(g,"_shared_clear",lambda:False)
    monkeypatch.setattr(g,"_windows_game_active",lambda:pytest.fail("shared hold bypassed"))
    assert g.game_active() is True
