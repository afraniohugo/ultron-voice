"""Voice Profiles: persisted voice configurations with engine-specific parameters.

Each profile defines a complete TTS configuration that can be selected by name.
Profiles are stored as JSON files and support all local engines.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .core.models import JobStatus

logger = logging.getLogger("ultron-voice.profiles")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
PROFILES_DIR = Path.home() / ".ultron_voice" / "profiles"
PROFILES_DIR.mkdir(parents=True, exist_ok=True)

PROFILE_NAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{1,64}$")

VALID_ENGINES = {
    "piper": ["model"],
    "espeak": ["voice", "speed"],
    "sapi": ["voice_id", "rate", "volume"],
    "qwen3": ["speaker", "temperature", "top_p"],
    "chatterbox_ptbr": ["exaggeration", "cfg_weight", "temperature"],
}

# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class VoiceProfile:
    """Complete voice profile with engine-specific configuration."""
    name: str
    engine: str
    language: str = "pt-BR"
    description: str = ""
    # Engine-specific parameters (validated against VALID_ENGINES)
    parameters: dict = field(default_factory=dict)
    # Metadata
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    checksum: str = ""

    def __post_init__(self):
        # Compute checksum of parameters
        params_json = json.dumps(self.parameters, sort_keys=True, ensure_ascii=False)
        object.__setattr__(self, 'checksum', hashlib.sha256(params_json.encode()).hexdigest()[:16])

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "VoiceProfile":
        return cls(**data)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, json_str: str) -> "VoiceProfile":
        return cls.from_dict(json.loads(json_str))

    def validate(self) -> tuple[bool, str]:
        """Validate profile name and parameters."""
        if not PROFILE_NAME_RE.fullmatch(self.name):
            return False, f"nome inválido: {self.name} (use apenas a-z A-Z 0-9 _ . -)"
        if self.engine not in VALID_ENGINES:
            return False, f"engine desconhecida: {self.engine}"
        allowed = VALID_ENGINES[self.engine]
        for key in self.parameters:
            if key not in allowed:
                return False, f"parâmetro inválido para {self.engine}: {key} (permitidos: {allowed})"
        return True, "ok"


# ---------------------------------------------------------------------------
# Profile Manager
# ---------------------------------------------------------------------------
class ProfileManager:
    """Manages persisted voice profiles."""

    def __init__(self, profiles_dir: Path | None = None):
        self.profiles_dir = profiles_dir or PROFILES_DIR
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        self._cache: dict[str, VoiceProfile] = {}

    def _profile_path(self, name: str) -> Path:
        safe_name = hashlib.sha256(name.encode()).hexdigest()[:16] + "_" + re.sub(r"[^a-zA-Z0-9_.-]", "_", name)
        return self.profiles_dir / f"{safe_name}.json"

    def save(self, profile: VoiceProfile) -> Path:
        """Save profile to disk."""
        valid, msg = profile.validate()
        if not valid:
            raise ValueError(msg)

        path = self._profile_path(profile.name)
        path.write_text(profile.to_json(), encoding="utf-8")
        self._cache[profile.name] = profile
        logger.info("perfil salvo: %s (%s)", profile.name, path)
        return path

    def load(self, name: str) -> VoiceProfile:
        """Load profile by name."""
        if name in self._cache:
            return self._cache[name]

        # Find by name (match the hash prefix or exact name in filename)
        for path in self.profiles_dir.glob("*.json"):
            try:
                profile = VoiceProfile.from_json(path.read_text(encoding="utf-8"))
                if profile.name == name:
                    self._cache[name] = profile
                    return profile
            except Exception:
                continue

        raise KeyError(f"perfil não encontrado: {name}")

    def delete(self, name: str) -> bool:
        """Delete profile by name."""
        profile = self.load(name)
        path = self._profile_path(name)
        if path.exists():
            path.unlink()
            self._cache.pop(name, None)
            logger.info("perfil removido: %s", name)
            return True
        return False

    def list(self) -> list[VoiceProfile]:
        """List all profiles."""
        profiles = []
        for path in self.profiles_dir.glob("*.json"):
            try:
                profile = VoiceProfile.from_json(path.read_text(encoding="utf-8"))
                profiles.append(profile)
                self._cache[profile.name] = profile
            except Exception as e:
                logger.warning("perfil inválido ignorado: %s (%s)", path, e)
        return sorted(profiles, key=lambda p: p.name)

    def exists(self, name: str) -> bool:
        try:
            self.load(name)
            return True
        except KeyError:
            return False

    def get_by_engine(self, engine: str) -> list[VoiceProfile]:
        """Get all profiles for a specific engine."""
        return [p for p in self.list() if p.engine == engine]


# ---------------------------------------------------------------------------
# Default Profile Builders
# ---------------------------------------------------------------------------
def default_piper_profile(name: str = "piper-ptbr", language: str = "pt-BR") -> VoiceProfile:
    """Create a default Piper PT-BR profile."""
    return VoiceProfile(
        name=name,
        engine="piper",
        language=language,
        description="Piper PT-BR polyglot medium",
        parameters={"model": "pt_BR-polyglot-medium"}
    )


def default_espeak_profile(name: str = "espeak-ptbr", language: str = "pt-BR") -> VoiceProfile:
    """Create a default eSpeak PT-BR profile."""
    return VoiceProfile(
        name=name,
        engine="espeak",
        language=language,
        description="eSpeak Portuguese Brazil",
        parameters={"voice": "pt-br", "speed": 140}
    )


def default_sapi_profile(name: str = "sapi-ptbr", language: str = "pt-BR") -> VoiceProfile:
    """Create a default Windows SAPI profile."""
    return VoiceProfile(
        name=name,
        engine="sapi",
        language=language,
        description="Windows SAPI Portuguese",
        parameters={"voice_id": "Microsoft Maria", "rate": 0, "volume": 100}
    )


def default_qwen3_profile(name: str = "qwen3-ryan", language: str = "Portuguese") -> VoiceProfile:
    """Create a default Qwen3-TTS profile (Ryan speaker)."""
    return VoiceProfile(
        name=name,
        engine="qwen3",
        language=language,
        description="Qwen3-TTS 0.6B CustomVoice - Ryan speaker",
        parameters={"speaker": "Ryan", "temperature": 0.7, "top_p": 0.9}
    )


def default_chatterbox_profile(name: str = "chatterbox-ptbr", language: str = "pt-BR") -> VoiceProfile:
    """Create a default Chatterbox PT-BR profile."""
    return VoiceProfile(
        name=name,
        engine="chatterbox_ptbr",
        language=language,
        description="ResembleAI Chatterbox Portuguese Brazil MIT",
        parameters={"exaggeration": 0.5, "cfg_weight": 0.5, "temperature": 0.7}
    )


def create_default_profiles() -> list[VoiceProfile]:
    """Create all default profiles."""
    return [
        default_piper_profile(),
        default_espeak_profile(),
        default_sapi_profile(),
        default_qwen3_profile(),
        default_chatterbox_profile(),
    ]


# ---------------------------------------------------------------------------
# Voice Cloning Request (for consent tracking)
# ---------------------------------------------------------------------------
@dataclass
class CloneRequest:
    """Voice cloning request with consent tracking."""
    id: str = field(default_factory=lambda: hashlib.sha256(
        datetime.now(timezone.utc).isoformat().encode()).hexdigest()[:12])
    reference_audio: str = ""
    target_profile_name: str = ""
    owner_name: str = ""
    owner_contact: str = ""
    consent_given: bool = False
    consent_timestamp: str = ""
    consent_method: str = ""  # "verbal", "written", "digital"
    purpose: str = ""
    status: JobStatus = JobStatus.PENDING
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "CloneRequest":
        return cls(**data)


class CloneRequestManager:
    """Manages voice cloning requests with consent tracking."""

    def __init__(self, requests_dir: Path | None = None):
        self.requests_dir = requests_dir or (Path.home() / ".ultron_voice" / "clone_requests")
        self.requests_dir.mkdir(parents=True, exist_ok=True)

    def _request_path(self, request_id: str) -> Path:
        return self.requests_dir / f"{request_id}.json"

    def create(self, request: CloneRequest) -> Path:
        path = self._request_path(request.id)
        path.write_text(json.dumps(request.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def load(self, request_id: str) -> CloneRequest:
        path = self._request_path(request_id)
        if not path.exists():
            raise KeyError(f"request not found: {request_id}")
        return CloneRequest.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def update(self, request: CloneRequest) -> Path:
        request.updated_at = datetime.now(timezone.utc).isoformat()
        path = self._request_path(request.id)
        path.write_text(json.dumps(request.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def list(self, status: JobStatus | None = None) -> list[CloneRequest]:
        requests = []
        for path in self.requests_dir.glob("*.json"):
            try:
                req = CloneRequest.from_dict(json.loads(path.read_text(encoding="utf-8")))
                if status is None or req.status == status:
                    requests.append(req)
            except Exception as e:
                logger.warning("request inválido ignorado: %s (%s)", path, e)
        return sorted(requests, key=lambda r: r.created_at, reverse=True)


# ---------------------------------------------------------------------------
# Generation History Integration
# ---------------------------------------------------------------------------
@dataclass
class GenerationRecord:
    """Single generation record for history tracking."""
    id: str = field(default_factory=lambda: hashlib.sha256(
        datetime.now(timezone.utc).isoformat().encode()).hexdigest()[:12])
    profile_name: str = ""
    engine: str = ""
    text: str = ""
    output_path: str = ""
    output_checksum: str = ""
    language: str = ""
    duration_seconds: float = 0.0
    generation_time_seconds: float = 0.0
    status: JobStatus = JobStatus.SUCCEEDED
    error: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


class GenerationHistory:
    """Tracks all TTS generations with checksums and metadata."""

    def __init__(self, history_dir: Path | None = None):
        self.history_dir = history_dir or (Path.home() / ".ultron_voice" / "history")
        self.history_dir.mkdir(parents=True, exist_ok=True)
        self._db_path = self.history_dir / "generations.db"
        self._init_db()

    def _init_db(self):
        import sqlite3
        conn = sqlite3.connect(self._db_path)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS generations (
                id TEXT PRIMARY KEY,
                profile_name TEXT,
                engine TEXT,
                text TEXT,
                output_path TEXT,
                output_checksum TEXT,
                language TEXT,
                duration_seconds REAL,
                generation_time_seconds REAL,
                status TEXT,
                error TEXT,
                created_at TEXT,
                metadata TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_profile ON generations(profile_name)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_engine ON generations(engine)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_created ON generations(created_at)")
        conn.commit()
        conn.close()

    def record(self, record: GenerationRecord) -> str:
        import sqlite3
        conn = sqlite3.connect(self._db_path)
        conn.execute("""
            INSERT INTO generations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            record.id, record.profile_name, record.engine, record.text,
            record.output_path, record.output_checksum, record.language,
            record.duration_seconds, record.generation_time_seconds,
            record.status.value, record.error, record.created_at,
            json.dumps(record.metadata, ensure_ascii=False)
        ))
        conn.commit()
        conn.close()
        return record.id

    def list(self, limit: int = 100, engine: str | None = None, profile: str | None = None,
             status: JobStatus | None = None) -> list[GenerationRecord]:
        import sqlite3
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row

        query = "SELECT * FROM generations WHERE 1=1"
        params = []
        if engine:
            query += " AND engine = ?"
            params.append(engine)
        if profile:
            query += " AND profile_name = ?"
            params.append(profile)
        if status:
            query += " AND status = ?"
            params.append(status.value)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)

        rows = conn.execute(query, params).fetchall()
        conn.close()

        records = []
        for row in rows:
            records.append(GenerationRecord(
                id=row["id"],
                profile_name=row["profile_name"],
                engine=row["engine"],
                text=row["text"],
                output_path=row["output_path"],
                output_checksum=row["output_checksum"],
                language=row["language"],
                duration_seconds=row["duration_seconds"],
                generation_time_seconds=row["generation_time_seconds"],
                status=JobStatus(row["status"]),
                error=row["error"],
                created_at=row["created_at"],
                metadata=json.loads(row["metadata"]) if row["metadata"] else {}
            ))
        return records

    def get(self, record_id: str) -> GenerationRecord | None:
        import sqlite3
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM generations WHERE id = ?", (record_id,)).fetchone()
        conn.close()
        if not row:
            return None
        return GenerationRecord(
            id=row["id"],
            profile_name=row["profile_name"],
            engine=row["engine"],
            text=row["text"],
            output_path=row["output_path"],
            output_checksum=row["output_checksum"],
            language=row["language"],
            duration_seconds=row["duration_seconds"],
            generation_time_seconds=row["generation_time_seconds"],
            status=JobStatus(row["status"]),
            error=row["error"],
            created_at=row["created_at"],
            metadata=json.loads(row["metadata"]) if row["metadata"] else {}
        )


# ---------------------------------------------------------------------------
# Global Instances
# ---------------------------------------------------------------------------
_profile_manager: ProfileManager | None = None
_clone_manager: CloneRequestManager | None = None
_generation_history: GenerationHistory | None = None


def get_profile_manager() -> ProfileManager:
    global _profile_manager
    if _profile_manager is None:
        _profile_manager = ProfileManager()
    return _profile_manager


def get_clone_manager() -> CloneRequestManager:
    global _clone_manager
    if _clone_manager is None:
        _clone_manager = CloneRequestManager()
    return _clone_manager


def get_generation_history() -> GenerationHistory:
    global _generation_history
    if _generation_history is None:
        _generation_history = GenerationHistory()
    return _generation_history


# ---------------------------------------------------------------------------
# Convenience Functions
# ---------------------------------------------------------------------------
def ensure_default_profiles() -> list[VoiceProfile]:
    """Create default profiles if they don't exist."""
    manager = get_profile_manager()
    created = []
    for profile in create_default_profiles():
        if not manager.exists(profile.name):
            manager.save(profile)
            created.append(profile)
    return created


def create_profile_from_cli(args) -> VoiceProfile:
    """Create a profile from CLI arguments."""
    import argparse
    if isinstance(args, argparse.Namespace):
        params = {k: v for k, v in vars(args).items() if k not in ["name", "engine", "language", "description"] and v is not None}
    else:
        params = {k: v for k, v in args.items() if k not in ["name", "engine", "language", "description"] and v is not None}

    profile = VoiceProfile(
        name=args.get("name") if isinstance(args, dict) else args.name,
        engine=args.get("engine") if isinstance(args, dict) else args.engine,
        language=args.get("language", "pt-BR") if isinstance(args, dict) else getattr(args, "language", "pt-BR"),
        description=args.get("description", "") if isinstance(args, dict) else getattr(args, "description", ""),
        parameters=params
    )
    return profile