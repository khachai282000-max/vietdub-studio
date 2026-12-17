from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


class Character(BaseModel):
    id: str = Field(..., description="Unique speaker ID, e.g. CHAR_1")
    name: str = Field(..., description="Character name or role label in Vietnamese")
    gender: Literal["male", "female", "child", "unknown"] = "unknown"
    age_group: Literal["child", "young", "adult", "elderly", "unknown"] = "adult"
    appearance: str = ""
    personality: str = ""
    voice_description: str = ""
    voice_id: str = ""
    voice_source: Literal["prebuilt", "designed", "edge"] = "prebuilt"
    color: str = "#6366f1"
    edge_pitch: str = "+0Hz"
    edge_rate: str = "+0%"


class DialogueSegment(BaseModel):
    id: int
    speaker_id: str
    start_sec: float
    end_sec: float
    zh_text: str = ""
    vi_text: str = ""
    emotion_style: str = "natural conversational"
    notes: str = ""
    # Populated after TTS synthesis
    audio_file: Optional[str] = None
    actual_duration_sec: Optional[float] = None
    speed_applied: Optional[float] = None
    status: Literal["pending", "synthesized", "error"] = "pending"
    error_message: Optional[str] = None


class AnalyzeRequest(BaseModel):
    api_key: Optional[str] = None
    analysis_model: str = "gemini-4-hydrogen"
    enable_verification_pass: bool = True
    translation_style: Literal["natural_dub", "movie_drama", "formal_doc", "comedy_lively"] = "natural_dub"
    tts_engine: Literal["gemini_flash", "gemini_lite", "edge_free"] = "gemini_flash"
    auto_design_voices: bool = False
    reset_checkpoints: bool = False


class DubRequest(BaseModel):
    api_key: Optional[str] = None
    tts_engine: Literal["gemini_flash", "gemini_lite", "edge_free"] = "gemini_flash"
    audio_mix_mode: Literal["smart_ducking", "vocal_suppress_duck", "low_bgm", "mute_original"] = "smart_ducking"
    original_volume: float = Field(default=0.14, ge=0.0, le=1.0)
    dub_volume: float = Field(default=1.05, ge=0.1, le=2.0)
    max_speedup: float = Field(default=1.38, ge=1.0, le=1.8)
    burn_subtitles: bool = False
    auto_design_voices: bool = False
    auto_fallback_edge: bool = True
    force_resynthesize: bool = False
    # Post-production & Branded Review / Reels options
    trim_start_sec: float = Field(default=0.0, ge=0.0)
    trim_end_sec: float = Field(default=0.0, ge=0.0)
    custom_bgm_volume: float = Field(default=0.22, ge=0.0, le=1.0)
    enable_review_frame: bool = False
    review_title: str = ""
    channel_name: str = ""
    review_resolution: Literal["720p", "540p"] = "720p"


class VoicePreviewRequest(BaseModel):
    api_key: Optional[str] = None
    voice_id: str
    tts_engine: Literal["gemini_flash", "gemini_lite", "edge_free"] = "gemini_flash"
    text: str = "Xin chào! Đây là giọng lồng tiếng thử nghiệm cho nhân vật trong video."
    style: str = "natural and expressive"
    gender: str = "unknown"
    edge_pitch: str = "+0Hz"
    edge_rate: str = "+0%"


class DesignVoiceRequest(BaseModel):
    api_key: Optional[str] = None
    character_id: str
    display_name: str
    gender: Literal["male", "female", "neutral"] = "female"
    prompt_description: str
    tts_engine: Literal["gemini_flash", "gemini_lite"] = "gemini_flash"


class ProjectUpdateRequest(BaseModel):
    characters: list[Character]
    segments: list[DialogueSegment]


class LoginRequest(BaseModel):
    username: str
    password: str


class RegisterRequest(BaseModel):
    username: str
    display_name: str = ""
    password: str


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class AdminCreateUserRequest(BaseModel):
    username: str
    display_name: str = ""
    password: str
    role: Literal["admin", "user"] = "user"
    status: Literal["active", "pending", "locked"] = "active"
    max_projects: int = Field(default=30, ge=0, le=1000)


class AdminUpdateUserRequest(BaseModel):
    display_name: Optional[str] = None
    status: Optional[Literal["active", "pending", "locked"]] = None
    role: Optional[Literal["admin", "user"]] = None
    max_projects: Optional[int] = Field(default=None, ge=0, le=1000)
    new_password: Optional[str] = None


class ProjectState(BaseModel):
    id: str
    owner_id: Optional[int] = None
    owner_username: str = ""
    filename: str
    video_path: str
    duration_sec: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    status: Literal[
        "uploaded",
        "analyzing",
        "verifying",
        "analyzed",
        "designing_voices",
        "synthesizing",
        "mixing",
        "completed",
        "error",
    ] = "uploaded"
    progress: int = 0
    status_message: str = "Đã tải video lên"
    error: Optional[str] = None
    analysis_summary: str = ""
    audit_report: str = ""
    characters: list[Character] = Field(default_factory=list)
    segments: list[DialogueSegment] = Field(default_factory=list)
    output_video_path: Optional[str] = None
    output_srt_path: Optional[str] = None
    custom_bgm_path: Optional[str] = None
    custom_bgm_name: Optional[str] = None
    logo_path: Optional[str] = None
    logo_name: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""
