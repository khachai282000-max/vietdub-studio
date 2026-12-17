from __future__ import annotations

import asyncio
import base64
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from google import genai

from .gemini_analyzer import JobCancelledError, resolve_api_key

TTS_MODEL_MAP = {
    "gemini_flash": "gemini-3.8-flash-tts",
    "gemini_lite": "gemini-3.8-flash-lite-tts",
}

_TTS_PACE_LOCK = threading.Lock()
_LAST_TTS_CALL_TS = 0.0


def _pace_gemini_tts(min_interval_sec: float = 0.65) -> None:
    """Prevents burst RPM throttling on Gemini TTS by spacing outgoing requests smoothly."""
    global _LAST_TTS_CALL_TS
    with _TTS_PACE_LOCK:
        now = time.monotonic()
        wait = min_interval_sec - (now - _LAST_TTS_CALL_TS)
        if wait > 0:
            time.sleep(wait)
        _LAST_TTS_CALL_TS = time.monotonic()


def design_custom_voice(
    api_key: Optional[str],
    display_name: str,
    gender: str,
    prompt_description: str,
    tts_engine: str = "gemini_flash",
    preview_out_path: Optional[Path] = None,
) -> tuple[str, Optional[Path]]:
    """
    Uses Gemini 3.8 Voice Design (POST /v1beta/voices) to generate a brand-new,
    persistent unique Vietnamese vocal persona for a specific character.
    """
    key = resolve_api_key(api_key)
    model_name = TTS_MODEL_MAP.get(tts_engine, "gemini-3.8-flash-tts")
    client = genai.Client(api_key=key, http_options={"api_version": "v1beta", "timeout": 120_000})

    api_gender = gender if gender in ("male", "female", "neutral") else "neutral"
    rich_prompt = (
        f"A native Vietnamese speaker. {prompt_description.strip()} "
        "Clear Vietnamese pronunciation, expressive natural dubbing acting."
    )

    created_voice = client.voices.create(
        store=True,
        voice={
            "model": model_name,
            "type": "prompted",
            "display_name": display_name[:64],
            "gender": api_gender,
            "language_code": "vi-VN",
            "prompted": {"input": rich_prompt},
        },
    )

    saved_preview: Optional[Path] = None
    if preview_out_path and created_voice.sample_audio and created_voice.sample_audio.data:
        preview_out_path.parent.mkdir(parents=True, exist_ok=True)
        preview_out_path.write_bytes(base64.b64decode(created_voice.sample_audio.data))
        saved_preview = preview_out_path

    return created_voice.id, saved_preview


def _extract_retry_after_seconds(err_msg: str, default_sec: int = 18) -> int:
    import re
    m = re.search(r"retry\s*(?:in|after)\s*(\d+(?:\.\d+)?)\s*s", err_msg, re.IGNORECASE)
    if m:
        return max(5, min(65, int(float(m.group(1)) + 1.5)))
    m2 = re.search(r"(\d+)\s*seconds?", err_msg, re.IGNORECASE)
    if m2:
        val = int(m2.group(1))
        if 3 <= val <= 65:
            return val + 1
    return default_sec


def _is_daily_quota_error(err_msg: str) -> bool:
    low = err_msg.lower()
    return any(k in low for k in ("per day", "per_day", "daily", "rpd", "generate_requests_per_model_per_day"))


def _sleep_with_countdown(
    seconds: int,
    prefix: str,
    cancel_event: Optional[threading.Event],
    on_status: Optional[Callable[[str], None]],
) -> None:
    for rem in range(seconds, 0, -1):
        if cancel_event and cancel_event.is_set():
            raise JobCancelledError("Người dùng đã hủy tác vụ.")
        if on_status:
            on_status(f"{prefix} (tự tiếp tục sau {rem}s)...")
        time.sleep(1.0)


def _build_gendered_style(style: str, gender: str) -> str:
    base = (style or "natural conversational Vietnamese dubbing").strip()
    if gender == "male":
        prefix = "consistent masculine male Vietnamese voice, "
    elif gender == "female":
        prefix = "consistent feminine female Vietnamese voice, "
    elif gender == "child":
        prefix = "consistent bright cute child Vietnamese voice, "
    else:
        prefix = "consistent Vietnamese voice, "
    return (prefix + base)[:180]


def synthesize_gemini_tts(
    text: str,
    voice_id: str,
    out_wav_path: Path,
    api_key: Optional[str] = None,
    tts_engine: str = "gemini_flash",
    style: str = "natural conversational",
    gender: str = "unknown",
    retries: int = 3,
    allow_model_switch: bool = False,
    cancel_event: Optional[threading.Event] = None,
    on_status: Optional[Callable[[str], None]] = None,
) -> Path:
    """
    Synthesizes a single Vietnamese line using ONE locked Gemini 3.8 TTS model
    so a character's voice identity stays 100% consistent across all lines.
    """
    key = resolve_api_key(api_key)
    primary_model = TTS_MODEL_MAP.get(tts_engine, "gemini-3.8-flash-tts")
    alt_model = "gemini-3.8-flash-lite-tts" if primary_model == "gemini-3.8-flash-tts" else "gemini-3.8-flash-tts"
    model_candidates = [primary_model, alt_model] if allow_model_switch else [primary_model]

    client = genai.Client(
        api_key=key,
        http_options={
            "api_version": "v1beta",
            "timeout": 25_000,
            "retry_options": {"attempts": 1},
        },
    )

    clean_text = text.strip()
    if not clean_text:
        raise ValueError("Nội dung lời thoại trống, không thể tổng hợp giọng nói.")

    last_err: Optional[Exception] = None
    for m_idx, model_name in enumerate(model_candidates):
        max_try = retries if m_idx == 0 else 2
        for attempt in range(1, max_try + 1):
            if cancel_event and cancel_event.is_set():
                raise JobCancelledError("Người dùng đã hủy tác vụ.")
            try:
                _pace_gemini_tts(2.4)
                interaction = client.interactions.create(
                    model=model_name,
                    timeout=25.0,
                    input=[
                        {
                            "type": "user_input",
                            "content": [
                                {
                                    "type": "text",
                                    "text": clean_text,
                                    "annotations": [
                                        {
                                            "type": "speech_metadata",
                                            "style": _build_gendered_style(style, gender),
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                    response_format={"type": "audio"},
                    generation_config={
                        "speech_config": [
                            {"voice": voice_id},
                        ]
                    },
                )
                audio_obj = interaction.output_audio
                if not audio_obj or not audio_obj.data:
                    raise RuntimeError("Gemini TTS không trả về dữ liệu âm thanh.")

                out_wav_path.parent.mkdir(parents=True, exist_ok=True)
                out_wav_path.write_bytes(base64.b64decode(audio_obj.data))
                return out_wav_path
            except JobCancelledError:
                raise
            except Exception as exc:
                last_err = exc
                err_str = str(exc)
                err_low = err_str.lower()
                is_rate_limit = any(k in err_low for k in ("429", "resource_exhausted", "rate limit", "quota"))
                is_overload = any(
                    k in err_low
                    for k in ("503", "500", "502", "504", "unavailable", "overloaded", "high demand", "timeout", "timed out")
                )
                if not (is_rate_limit or is_overload):
                    raise RuntimeError(f"Lỗi Gemini TTS (voice={voice_id}): {exc}")

                if is_rate_limit:
                    if _is_daily_quota_error(err_str):
                        if on_status and m_idx + 1 < len(model_candidates):
                            on_status(f"{model_name} hết hạn mức ngày, chuyển ngay sang {model_candidates[m_idx + 1]}...")
                        break  # Don't waste time sleeping on daily quota
                    if attempt < max_try:
                        wait_s = _extract_retry_after_seconds(err_str, default_sec=18)
                        _sleep_with_countdown(
                            wait_s,
                            f"{model_name} chạm giới hạn phút (429)",
                            cancel_event,
                            on_status,
                        )
                    else:
                        if on_status and m_idx + 1 < len(model_candidates):
                            on_status(f"{model_name} bận 429, chuyển sang {model_candidates[m_idx + 1]}...")
                        time.sleep(1.5)
                else:
                    if on_status:
                        nxt = model_candidates[m_idx + 1] if m_idx + 1 < len(model_candidates) else model_name
                        on_status(f"{model_name} bị chậm/503, chuyển nhanh sang {nxt}...")
                    break

    raise RuntimeError(
        f"Gemini TTS ({primary_model} & {alt_model}) đang quá tải hoặc hết hạn mức (429/503). Chi tiết: {last_err}"
    )


async def _synthesize_edge_async(
    text: str,
    voice_id: str,
    out_mp3_path: Path,
) -> None:
    import edge_tts

    voice = voice_id if voice_id.startswith("vi-VN-") else "vi-VN-HoaiMyNeural"
    communicate = edge_tts.Communicate(
        text=text.strip(),
        voice=voice,
        connect_timeout=15,
        receive_timeout=20,
    )
    out_mp3_path.parent.mkdir(parents=True, exist_ok=True)
    await communicate.save(str(out_mp3_path))


def _pitch_str_to_ratio(pitch: str) -> float:
    """Converts e.g. '+16Hz' or '-32Hz' into a natural FFmpeg pitch multiplier."""
    import re
    m = re.search(r"([+-]?\d+)", pitch or "0")
    hz = int(m.group(1)) if m else 0
    # Clamp smoothly to [0.80, 1.24] so every character sounds clearly distinct yet natural
    ratio = 1.0 + (hz / 180.0)
    return max(0.80, min(1.24, ratio))


def synthesize_edge_tts(
    text: str,
    voice_id: str,
    out_wav_path: Path,
    pitch: str = "+0Hz",
    rate: str = "+0%",
    gender: str = "unknown",
    ffmpeg_bin: Optional[str] = None,
    retries: int = 7,
    allow_gtts_fallback: bool = False,
    cancel_event: Optional[threading.Event] = None,
    on_status: Optional[Callable[[str], None]] = None,
) -> Path:
    """
    Synthesizes speech using Microsoft Edge Neural Vietnamese voices.
    IMPORTANT FOR VOICE CONSISTENCY:
    - Uses patient retries (up to 7x with smooth backoff) so Microsoft Edge Neural succeeds
      on 100% of lines using the EXACT SAME vocal identity (NamMinh / HoaiMy) per character.
    - NEVER silently swaps individual lines to gTTS (which has a completely different voice
      and would make 1 character sound like 2 different people!). Only uses gTTS if explicitly
      requested for the whole character/video.
    """
    import subprocess
    from .audio_video_engine import get_ffmpeg_exe

    ff = ffmpeg_bin or get_ffmpeg_exe()
    tmp_mp3 = out_wav_path.with_suffix(".edge.mp3")
    last_err: Optional[Exception] = None
    got_mp3 = False
    used_gtts = False

    eff_voice = voice_id
    if gender == "male" and "NamMinh" not in (eff_voice or ""):
        eff_voice = "vi-VN-NamMinhNeural"
    elif gender in ("female", "child") and "HoaiMy" not in (eff_voice or ""):
        eff_voice = "vi-VN-HoaiMyNeural"

    for attempt in range(1, retries + 1):
        if cancel_event and cancel_event.is_set():
            raise JobCancelledError("Người dùng đã hủy tác vụ.")
        try:
            _pace_gemini_tts(0.55)
            asyncio.run(_synthesize_edge_async(text, eff_voice, tmp_mp3))
            if tmp_mp3.exists() and tmp_mp3.stat().st_size >= 100:
                got_mp3 = True
                break
            raise RuntimeError("Edge TTS trả về file âm thanh rỗng.")
        except JobCancelledError:
            raise
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                wait_s = min(8.0, 1.5 * attempt)
                if on_status:
                    on_status(f"Edge TTS ngắt kết nối tạm thời (1006), giữ nguyên giọng nhân vật — thử lại {attempt + 1}/{retries}...")
                time.sleep(wait_s)

    if not got_mp3 and allow_gtts_fallback:
        try:
            from gtts import gTTS

            if on_status:
                on_status("Dùng gTTS đồng bộ cho toàn nhân vật...")
            tts = gTTS(text=text.strip(), lang="vi", slow=False)
            tmp_mp3.parent.mkdir(parents=True, exist_ok=True)
            tts.save(str(tmp_mp3))
            if tmp_mp3.exists() and tmp_mp3.stat().st_size >= 100:
                got_mp3 = True
                used_gtts = True
        except Exception as gtts_exc:
            raise RuntimeError(f"Lỗi Edge TTS ({last_err}) và gTTS ({gtts_exc})")

    if not got_mp3:
        raise RuntimeError(
            f"Microsoft Edge TTS ngắt kết nối (1006) sau {retries} lần thử (hệ thống không tự đổi sang giọng lạ để tránh lệch giọng nhân vật). Chi tiết: {last_err}"
        )

    is_male_voice = (gender == "male") or ("NamMinh" in (eff_voice or ""))
    if used_gtts and is_male_voice:
        ratio = 0.76
    else:
        ratio = _pitch_str_to_ratio(pitch)
        if is_male_voice:
            ratio = min(ratio, 1.05)
        elif gender == "female":
            ratio = max(ratio, 0.92)

    af_filters: list[str] = []
    if abs(ratio - 1.0) > 0.015:
        shifted_sr = int(round(24000 * ratio))
        tempo_comp = 1.0 / ratio
        af_filters.append(f"asetrate={shifted_sr},aresample=24000,atempo={tempo_comp:.4f}")
    if is_male_voice:
        af_filters.append("equalizer=f=145:t=h:w=130:g=4")
    elif gender in ("female", "child"):
        af_filters.append("equalizer=f=3200:t=h:w=1200:g=2.5")

    cmd = [ff, "-y", "-i", str(tmp_mp3)]
    if af_filters:
        cmd += ["-af", ",".join(af_filters)]
    cmd += ["-ar", "24000", "-ac", "1", str(out_wav_path)]
    subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if tmp_mp3.exists():
        tmp_mp3.unlink(missing_ok=True)
    return out_wav_path


def synthesize_line(
    text: str,
    voice_id: str,
    out_wav_path: Path,
    tts_engine: str = "gemini_flash",
    api_key: Optional[str] = None,
    style: str = "natural conversational",
    gender: str = "unknown",
    edge_pitch: str = "+0Hz",
    edge_rate: str = "+0%",
    allow_gtts_fallback: bool = False,
    allow_model_switch: bool = False,
    cancel_event: Optional[threading.Event] = None,
    on_status: Optional[Callable[[str], None]] = None,
) -> Path:
    if tts_engine == "edge_free":
        return synthesize_edge_tts(
            text=text,
            voice_id=voice_id,
            out_wav_path=out_wav_path,
            pitch=edge_pitch,
            rate=edge_rate,
            gender=gender,
            allow_gtts_fallback=allow_gtts_fallback,
            cancel_event=cancel_event,
            on_status=on_status,
        )
    return synthesize_gemini_tts(
        text=text,
        voice_id=voice_id,
        out_wav_path=out_wav_path,
        api_key=api_key,
        tts_engine=tts_engine,
        style=style,
        gender=gender,
        allow_model_switch=allow_model_switch,
        cancel_event=cancel_event,
        on_status=on_status,
    )
