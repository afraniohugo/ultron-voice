"""Use the already approved Studio narration runtime; never launch another model."""
from __future__ import annotations
import asyncio
import hashlib
import http.client
import json
import re
import threading

_lock=threading.Lock()
_id=re.compile(r"^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$")

def _http(path, body=None, *, audio=False, timeout=10):
    conn=http.client.HTTPConnection("127.0.0.1",8779,timeout=timeout)
    try:
        conn.request("GET" if body is None else "POST",path,body=None if body is None else json.dumps(body,ensure_ascii=False).encode("utf-8"),headers={"Content-Type":"application/json"})
        res=conn.getresponse()
        if not 200<=res.status<300: raise RuntimeError("STUDIO_HTTP_"+str(res.status))
        data=res.read(16*1024*1024+1)
        if len(data)>16*1024*1024: raise RuntimeError("STUDIO_RESPONSE_TOO_LARGE")
        return data if audio else json.loads(data)
    finally: conn.close()

def _verify(r,text,profile):
    if not isinstance(r,dict) or not _id.fullmatch(str(r.get("id",""))): raise RuntimeError("NARRATION_RECEIPT_INVALID")
    if (r.get("state") not in ("NARRATION_READY","CAPTIONS_READY") or r.get("text")!=text or r.get("profile_id")!=profile or
        r.get("engine")!="ultron_voice_qwen3_cpu" or r.get("owner_approved") is not True or any(r.get(k) is not False for k in ("gpu_used","network_used","biometric_clone","publication_allowed"))):
        raise RuntimeError("NARRATION_NOT_APPROVED")
    wav=r.get("wav") or {}
    path="/api/narrations/"+r["id"]+"/audio"
    data=_http(path,audio=True)
    if len(data)!=wav.get("bytes") or hashlib.sha256(data).hexdigest()!=wav.get("sha256") or wav.get("clipped_samples")!=0:
        raise RuntimeError("NARRATION_INTEGRITY_FAILED")
    return {"id":r["id"],"state":r["state"],"profile_id":profile,"sha256":wav["sha256"],"duration_s":wav["duration_s"],"audio_url":"http://127.0.0.1:8779"+path,"publication_allowed":False}

def _run(text,profile_id,generate):
    if not isinstance(text,str) or not 1<=len(text.strip())<=280 or any(ord(c)<32 or ord(c)==127 for c in text): raise ValueError("INVALID_TEXT")
    if not isinstance(profile_id,str) or not re.fullmatch(r"qwen3-[a-z_]+",profile_id): raise ValueError("INVALID_PROFILE")
    text=text.strip()
    profiles=_http("/api/narrations/profiles")
    if not isinstance(profiles,list) or not any(p.get("id")==profile_id and p.get("owner_approved") is True and p.get("biometric_clone") is False and p.get("engine")=="qwen3_cpu" for p in profiles):
        raise ValueError("PROFILE_NOT_APPROVED")
    with _lock:
        for r in _http("/api/narrations"):
            if r.get("text")==text and r.get("profile_id")==profile_id and r.get("state") in ("NARRATION_READY","CAPTIONS_READY"):
                return {**_verify(_http("/api/narrations/"+r["id"]),text,profile_id),"reused":True}
        if generate is not True:return {"state":"NOT_FOUND","generation_started":False}
        # One explicit request, no automatic retry if connection/receipt fails.
        r=_http("/api/narrations",{"text":text,"profile_id":profile_id},timeout=210)
        return {**_verify(r,text,profile_id),"reused":False}

async def approved_narration(text:str, profile_id:str, generate:bool=False)->str:
    """Find a verified approved pt-BR narration in Studio; generate only if requested. No capture, cloning or publication."""
    return json.dumps(await asyncio.to_thread(_run,text,profile_id,generate),ensure_ascii=False)
