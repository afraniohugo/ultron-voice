import hashlib
import pytest
from ultron_voice import studio_narration as n

def test_reuse_and_no_generation(monkeypatch):
    text="Teste"; profile="qwen3-vivian"; ident="12345678-1234-1234-1234-123456789abc"; data=b"wav"
    receipt=dict(id=ident,text=text,profile_id=profile,state="NARRATION_READY",engine="ultron_voice_qwen3_cpu",owner_approved=True,gpu_used=False,network_used=False,biometric_clone=False,publication_allowed=False,wav=dict(bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),clipped_samples=0,duration_s=1))
    def fake(path,body=None,**kw):
        assert body is None
        if path.endswith("/profiles"):return [dict(id=profile,owner_approved=True,biometric_clone=False,engine="qwen3_cpu")]
        if path.endswith("/audio"):return data
        if path.endswith(ident):return receipt
        return [receipt]
    monkeypatch.setattr(n,"_http",fake)
    assert n._run(text,profile,False)["reused"] is True
    assert n._run("different",profile,False)["state"]=="NOT_FOUND"

def test_reject_unapproved(monkeypatch):
    monkeypatch.setattr(n,"_http",lambda *a,**k:[])
    with pytest.raises(ValueError,match="PROFILE_NOT_APPROVED"):n._run("abc","qwen3-vivian",True)

def test_reject_bad_hash(monkeypatch):
    monkeypatch.setattr(n,"_http",lambda *a,**k:b"wrong")
    r=dict(id="12345678-1234-1234-1234-123456789abc",text="abc",profile_id="qwen3-vivian",state="NARRATION_READY",engine="ultron_voice_qwen3_cpu",owner_approved=True,gpu_used=False,network_used=False,biometric_clone=False,publication_allowed=False,wav=dict(bytes=5,sha256="0"*64,clipped_samples=0))
    with pytest.raises(RuntimeError,match="INTEGRITY"):n._verify(r,"abc","qwen3-vivian")
