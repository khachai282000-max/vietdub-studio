from __future__ import annotations

import json
import math
import mimetypes
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from google import genai

from .audio_video_engine import extract_media_chunk, get_ffmpeg_exe
from .models import Character, DialogueSegment
from .voices import assign_distinct_voices

# Videos longer than 5 minutes automatically split into 4.5-minute chunks with Global Character Memory & checkpoints
LONG_VIDEO_THRESHOLD_SEC = 300.0
CHUNK_DURATION_SEC = 270.0

STYLE_GUIDANCE = {
    "natural_dub": (
        "Dịch tự nhiên, trôi chảy như phim lồng tiếng Việt chuyên nghiệp; "
        "xưng hô đúng vai vế & độ tuổi (anh/em, cậu/tớ, tôi/ông, sư phụ/đệ tử, mẹ/con...)."
    ),
    "movie_drama": (
        "Dịch giàu cảm xúc điện ảnh/phim truyền hình Trung Quốc, giữ sắc thái kịch tính, "
        "cổ trang hoặc hiện đại phù hợp ngữ cảnh phim."
    ),
    "formal_doc": (
        "Dịch rõ ràng, chuẩn mực, chính xác thuật ngữ theo phong cách thuyết minh/tài liệu/tin tức."
    ),
    "comedy_lively": (
        "Dịch trẻ trung, dí dỏm, bắt nhịp hài hước và khẩu ngữ tự nhiên của người Việt."
    ),
}

MODEL_FALLBACK_ORDER: dict[str, list[str]] = {
    "gemini-3.5-flash-lite": ["gemini-3.5-flash-lite", "gemini-4-hydrogen", "gemini-4-neon"],
    "gemini-4-hydrogen": ["gemini-4-hydrogen", "gemini-3.5-flash-lite", "gemini-4-neon"],
    "gemini-4-neon": ["gemini-4-neon", "gemini-3.5-flash-lite", "gemini-4-hydrogen"],
}

MODEL_THINKING_LEVEL: dict[str, str] = {
    "gemini-4-hydrogen": "low",
    "gemini-4-neon": "low",
    "gemini-3.5-flash-lite": "minimal",
}

CHARACTER_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "description": "Mã nhân vật duy nhất dạng CHAR_1, CHAR_2, ..."},
        "name": {"type": "string", "description": "Tên hoặc vai trò nhân vật bằng tiếng Việt."},
        "gender": {"type": "string", "enum": ["male", "female", "child", "unknown"]},
        "age_group": {"type": "string", "enum": ["child", "young", "adult", "elderly", "unknown"]},
        "appearance": {"type": "string", "description": "Mô tả ngoại hình / trang phục hoặc 'Người dẫn chuyện / Ngoài hình'."},
        "personality": {"type": "string", "description": "Tính cách, thái độ khi nói."},
        "voice_description": {
            "type": "string",
            "description": "Mô tả chất giọng tiếng Anh ngắn gọn (male/female/child, tuổi, trầm/cao) cho TTS.",
        },
    },
    "required": ["id", "name", "gender", "age_group", "appearance", "voice_description"],
}

TRANSLATE_LOCKED_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "analysis_summary": {
            "type": "string",
            "description": "Tóm tắt ngắn gọn bối cảnh đoạn video và số nhân vật nói bằng tiếng Việt.",
        },
        "characters": {
            "type": "array",
            "items": CHARACTER_ITEM_SCHEMA,
        },
        "translations": {
            "type": "array",
            "description": "Danh sách bản dịch 1-1 tương ứng ĐẦY ĐỦ với TẤT CẢ các id từ 1 đến N (không được thiếu bất kỳ id nào).",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer", "description": "Khớp chính xác với id câu thoại đầu vào."},
                    "speaker_id": {"type": "string", "description": "Khớp với 1 id trong characters (hoặc CHAR_X đã có từ hồ sơ toàn phim)."},
                    "zh_text": {"type": "string", "description": "Lời tiếng Trung chuẩn (có thể sửa lỗi chính tả ASR dựa theo phụ đề trên hình)."},
                    "vi_text": {
                        "type": "string",
                        "description": "Bản dịch tiếng Việt tự nhiên, đủ nghĩa, độ dài vừa khớp thời lượng khung giờ của câu này.",
                    },
                    "emotion_style": {
                        "type": "string",
                        "description": "Biểu cảm ngắn bằng tiếng Anh cho TTS (vd: 'warm storytelling', 'excited', 'gentle').",
                    },
                },
                "required": ["id", "speaker_id", "zh_text", "vi_text", "emotion_style"],
            },
        },
        "missed_lines": {
            "type": "array",
            "description": "Chỉ thêm nếu nghe/thấy câu nói thực sự trong đoạn video mà bản chép lời bị sót hoàn toàn (dùng định dạng MM:SS.s tính từ đầu đoạn clip này).",
            "items": {
                "type": "object",
                "properties": {
                    "speaker_id": {"type": "string"},
                    "start_time": {"type": "string", "description": "Định dạng MM:SS.s tính từ 00:00.0 của đoạn clip này"},
                    "end_time": {"type": "string", "description": "Định dạng MM:SS.s tính từ 00:00.0 của đoạn clip này"},
                    "zh_text": {"type": "string"},
                    "vi_text": {"type": "string"},
                    "emotion_style": {"type": "string"},
                },
                "required": ["speaker_id", "start_time", "end_time", "zh_text", "vi_text", "emotion_style"],
            },
        },
    },
    "required": ["analysis_summary", "characters", "translations"],
}

VIDEO_ONLY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "analysis_summary": {"type": "string"},
        "characters": {"type": "array", "items": CHARACTER_ITEM_SCHEMA},
        "segments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "speaker_id": {"type": "string"},
                    "start_time": {"type": "string", "description": "BẮT BUỘC định dạng MM:SS.s (vd: 00:08.5 hoặc 01:24.0)."},
                    "end_time": {"type": "string", "description": "BẮT BUỘC định dạng MM:SS.s (vd: 00:12.0 hoặc 01:28.5)."},
                    "zh_text": {"type": "string"},
                    "vi_text": {"type": "string"},
                    "emotion_style": {"type": "string"},
                },
                "required": ["id", "speaker_id", "start_time", "end_time", "zh_text", "vi_text", "emotion_style"],
            },
        },
    },
    "required": ["analysis_summary", "characters", "segments"],
}

MISSING_PATCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "translations": TRANSLATE_LOCKED_SCHEMA["properties"]["translations"],
    },
    "required": ["translations"],
}


class JobCancelledError(RuntimeError):
    pass


def resolve_api_key(api_key: Optional[str] = None) -> str:
    key = (api_key or "").strip() or os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise ValueError(
            "Chưa có GEMINI_API_KEY. Hãy nhập API key trên giao diện web hoặc cấu hình biến môi trường GEMINI_API_KEY."
        )
    return key


def _is_retryable_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    retry_signals = (
        "503",
        "500",
        "502",
        "504",
        "429",
        "service_unavailable",
        "unavailable",
        "overloaded",
        "high demand",
        "resource_exhausted",
        "rate limit",
        "timeout",
        "timed out",
        "connection reset",
        "read error",
    )
    return any(sig in msg for sig in retry_signals)


def parse_timestamp_to_sec(val: Any, duration_sec: float = 0.0) -> float:
    if val is None:
        return 0.0
    if isinstance(val, (int, float)):
        sec = float(val)
        if duration_sec > 0 and sec > duration_sec and 100.0 <= sec < 1000.0:
            mins = int(sec // 100)
            rem = sec - mins * 100
            if rem < 60.0 and (mins * 60 + rem) <= duration_sec + 1.0:
                return round(mins * 60 + rem, 3)
        return max(0.0, round(sec, 3))

    s = str(val).strip()
    if not s:
        return 0.0
    if s.endswith("s") and ":" not in s:
        try:
            return max(0.0, round(float(s[:-1]), 3))
        except ValueError:
            pass
    if ":" in s:
        parts = s.split(":")
        try:
            nums = [float(p.strip()) for p in parts]
            if len(nums) == 2:
                return max(0.0, round(nums[0] * 60.0 + nums[1], 3))
            if len(nums) == 3:
                return max(0.0, round(nums[0] * 3600.0 + nums[1] * 60.0 + nums[2], 3))
        except ValueError:
            pass
    try:
        return parse_timestamp_to_sec(float(s), duration_sec)
    except ValueError:
        return 0.0


def _fmt_mmss(sec: float) -> str:
    s = max(0.0, sec)
    m = int(s // 60)
    rem = s - m * 60
    return f"{m:02d}:{rem:04.1f}"


def _extract_audio_for_asr(video_path: str) -> Path:
    src = Path(video_path)
    out_mp3 = src.parent / "asr_audio.mp3"
    ff = get_ffmpeg_exe()
    cmd = [
        ff,
        "-y",
        "-i",
        str(src),
        "-vn",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "libmp3lame",
        "-b:a",
        "64k",
        str(out_mp3),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0 or not out_mp3.exists() or out_mp3.stat().st_size < 200:
        out_wav = src.parent / "asr_audio.wav"
        subprocess.run(
            [ff, "-y", "-i", str(src), "-vn", "-ar", "16000", "-ac", "1", str(out_wav)],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return out_wav
    return out_mp3


def _create_analysis_proxy(video_path: str) -> tuple[str, Optional[Path]]:
    src = Path(video_path)
    # Direct upload to Gemini Files API is 20-50x faster than CPU re-encoding on low-vCPU cloud containers (e.g. Render 0.1 CPU)
    if not src.exists() or src.stat().st_size <= 65 * 1024 * 1024:
        return video_path, None

    proxy_path = src.parent / "analysis_proxy.mp4"
    try:
        ff = get_ffmpeg_exe()
        cmd = [
            ff,
            "-y",
            "-skip_frame",
            "nokey",
            "-i",
            str(src),
            "-vsync",
            "vfr",
            "-vf",
            "scale='min(480,iw)':-2",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-threads",
            "1",
            "-crf",
            "32",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-ac",
            "1",
            "-movflags",
            "+faststart",
            str(proxy_path),
        ]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if proc.returncode == 0 and proxy_path.exists() and proxy_path.stat().st_size > 1024:
            return str(proxy_path), proxy_path
    except Exception:
        pass
    return video_path, None


def _join_tokens_cleanly(tokens: list[str]) -> str:
    out: list[str] = []
    for raw in tokens:
        t = raw.strip()
        if not t:
            continue
        if not out:
            out.append(t)
            continue
        prev = out[-1]
        prev_is_ascii = prev[-1].isascii() and prev[-1].isalnum()
        cur_is_ascii = t[0].isascii() and t[0].isalnum()
        if prev_is_ascii and cur_is_ascii:
            out.append(" " + t)
        else:
            out.append(t)
    return "".join(out).strip()


def group_words_into_segments(
    words: list[dict[str, Any]],
    duration_sec: float,
) -> list[dict[str, Any]]:
    if not words:
        return []

    segments: list[dict[str, Any]] = []
    cur_tokens: list[str] = []
    cur_speaker = words[0].get("speaker") or "spk_1"
    cur_start = float(words[0]["start_sec"])
    cur_end = float(words[0]["end_sec"])

    sentence_end_chars = ("。", "！", "？", "!", "?", "；", ";")
    clause_chars = ("，", ",", "、")

    def flush() -> None:
        nonlocal cur_tokens, cur_start, cur_end, cur_speaker
        text = _join_tokens_cleanly(cur_tokens)
        if text:
            s0 = max(0.0, cur_start)
            e0 = max(s0 + 0.35, cur_end)
            if duration_sec > 0:
                s0 = min(s0, max(0.0, duration_sec - 0.35))
                e0 = min(e0, duration_sec)
            segments.append(
                {
                    "id": len(segments) + 1,
                    "acoustic_speaker": cur_speaker,
                    "start_sec": round(s0, 2),
                    "end_sec": round(e0, 2),
                    "zh_text": text,
                }
            )
        cur_tokens = []

    for w in words:
        w_text = str(w.get("text") or "").strip()
        if not w_text:
            continue
        w_spk = str(w.get("speaker") or cur_speaker or "spk_1").strip()
        w_start = float(w.get("start_sec", cur_end))
        w_end = max(w_start + 0.05, float(w.get("end_sec", w_start + 0.25)))

        if not cur_tokens:
            cur_speaker = w_spk
            cur_start = w_start
            cur_end = w_end
            cur_tokens = [w_text]
            continue

        pause = w_start - cur_end
        cur_dur = w_end - cur_start
        prev_token = cur_tokens[-1]

        should_split = False
        if w_spk != cur_speaker:
            should_split = True
        elif pause >= 1.15:
            should_split = True
        elif prev_token.endswith(sentence_end_chars) and cur_dur >= 1.4:
            should_split = True
        elif cur_dur >= 6.0 and (pause >= 0.30 or prev_token.endswith(clause_chars)):
            should_split = True
        elif cur_dur >= 8.5:
            should_split = True

        if should_split:
            flush()
            cur_speaker = w_spk
            cur_start = w_start
            cur_end = w_end
            cur_tokens = [w_text]
        else:
            cur_tokens.append(w_text)
            cur_end = max(cur_end, w_end)

    flush()
    return segments


def _transcribe_audio_file_with_timestamps(
    api_key: str,
    audio_path: Path,
    clip_duration_sec: float,
    label_prefix: str,
    base_pct: int,
    report: Callable[[str, int, str], None],
    cancel_event: Optional[threading.Event] = None,
) -> list[dict[str, Any]]:
    client_beta = genai.Client(
        api_key=api_key,
        http_options={"api_version": "v1beta", "timeout": 90_000, "retry_options": {"attempts": 1}},
    )
    uploaded_audio = None
    try:
        if cancel_event and cancel_event.is_set():
            raise JobCancelledError("Người dùng đã hủy tác vụ.")

        report("analyzing", base_pct, f"{label_prefix}Đang gửi âm thanh tới Gemini 3.5 Transcribe để bắt mốc giây từng từ...")
        mime = "audio/mpeg" if audio_path.suffix.lower() == ".mp3" else "audio/wav"
        uploaded_audio = client_beta.files.upload(file=str(audio_path), config={"mime_type": mime})

        wait_ticks = 0
        while uploaded_audio.state and uploaded_audio.state.name != "ACTIVE":
            if cancel_event and cancel_event.is_set():
                raise JobCancelledError("Người dùng đã hủy tác vụ.")
            if uploaded_audio.state.name == "FAILED":
                return []
            wait_ticks += 1
            time.sleep(1.5)
            uploaded_audio = client_beta.files.get(name=uploaded_audio.name)
            if wait_ticks > 25:
                break

        report("analyzing", base_pct + 4, f"{label_prefix}Gemini 3.5 Transcribe đang bóc tách 100% lời thoại & mốc thời gian...")
        response = client_beta.interactions.create(
            model="gemini-3.5-transcribe",
            timeout=90.0,
            input=[{"type": "audio", "uri": uploaded_audio.uri, "mime_type": uploaded_audio.mime_type or mime}],
            generation_config={
                "transcription_config": {
                    "mode": {
                        "type": "verbatim",
                        "diarization_mode": "speaker",
                        "timestamp_granularities": ["word"],
                    }
                }
            },
        )

        raw_words: list[dict[str, Any]] = []
        for step in getattr(response, "steps", []) or []:
            for content in getattr(step, "content", []) or []:
                for ann in getattr(content, "annotations", []) or []:
                    if getattr(ann, "type", None) == "word_info":
                        txt = getattr(ann, "text", "") or ""
                        s_off = parse_timestamp_to_sec(getattr(ann, "start_offset", None), clip_duration_sec)
                        e_off = parse_timestamp_to_sec(getattr(ann, "end_offset", None), clip_duration_sec)
                        spk = getattr(ann, "speaker", None) or "spk_1"
                        if txt.strip():
                            raw_words.append(
                                {
                                    "text": txt,
                                    "speaker": spk,
                                    "start_sec": s_off,
                                    "end_sec": max(s_off + 0.05, e_off),
                                }
                            )

        if not raw_words:
            return []

        return group_words_into_segments(raw_words, clip_duration_sec)
    finally:
        if uploaded_audio is not None:
            try:
                client_beta.files.delete(name=uploaded_audio.name)
            except Exception:
                pass


def _extract_json(text: str) -> dict[str, Any]:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return json.loads(cleaned)


def _call_json_interaction(
    client: genai.Client,
    model_name: str,
    input_blocks: list[dict[str, Any]],
    schema: dict[str, Any],
    pass_label: str,
    base_pct: int,
    max_pct: int,
    report: Callable[[str, int, str], None],
    stage_status: str,
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    thinking_level = MODEL_THINKING_LEVEL.get(model_name, "low")
    t_start = time.time()
    last_report = 0.0
    text_chunks: list[str] = []

    report(stage_status, base_pct, f"{pass_label} ({model_name})...")

    try:
        stream = client.interactions.create(
            model=model_name,
            timeout=95.0,
            input=input_blocks,
            generation_config={"thinking_level": thinking_level},
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
            stream=True,
        )

        for event in stream:
            if cancel_event and cancel_event.is_set():
                raise JobCancelledError("Người dùng đã hủy tác vụ.")
            ev_type = getattr(event, "event_type", "")
            if ev_type == "step.delta":
                delta = getattr(event, "delta", None)
                if delta and getattr(delta, "type", "") == "text":
                    text_chunks.append(getattr(delta, "text", "") or "")
                now = time.time()
                if now - last_report >= 1.5:
                    elapsed = int(now - t_start)
                    got_chars = sum(len(c) for c in text_chunks)
                    if got_chars > 0:
                        est_pct = min(max_pct, base_pct + max(1, int((got_chars / 5000) * max(1, max_pct - base_pct))))
                        report(
                            stage_status,
                            est_pct,
                            f"{pass_label} ({model_name}): đã nhận {got_chars:,} ký tự ({elapsed}s)...",
                        )
                    else:
                        report(
                            stage_status,
                            min(max_pct, base_pct + 1),
                            f"{pass_label} ({model_name}): đang xử lý ({elapsed}s)...",
                        )
                    last_report = now

        full_text = "".join(text_chunks).strip()
        if full_text:
            return _extract_json(full_text)
    except json.JSONDecodeError:
        if cancel_event and cancel_event.is_set():
            raise JobCancelledError("Người dùng đã hủy tác vụ.")
        report(stage_status, min(max_pct, base_pct + 2), f"{pass_label} ({model_name}): đang đồng bộ lại JSON đầy đủ...")
        unary = client.interactions.create(
            model=model_name,
            timeout=95.0,
            input=input_blocks,
            generation_config={"thinking_level": thinking_level},
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": schema,
            },
            stream=False,
        )
        return _extract_json(unary.output_text or "{}")

    unary = client.interactions.create(
        model=model_name,
        timeout=95.0,
        input=input_blocks,
        generation_config={"thinking_level": thinking_level},
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": schema,
        },
        stream=False,
    )
    return _extract_json(unary.output_text or "{}")


def _call_interaction_with_fallback(
    client: genai.Client,
    primary_model: str,
    input_blocks: list[dict[str, Any]],
    schema: dict[str, Any],
    pass_label: str,
    base_pct: int,
    max_pct: int,
    report: Callable[[str, int, str], None],
    stage_status: str,
    cancel_event: Optional[threading.Event] = None,
) -> tuple[dict[str, Any], str]:
    models = MODEL_FALLBACK_ORDER.get(primary_model, [primary_model, "gemini-3.5-flash-lite", "gemini-4-hydrogen"])
    unique_models: list[str] = []
    for m in models:
        if m not in unique_models:
            unique_models.append(m)

    last_err: Optional[Exception] = None
    for m_idx, model_name in enumerate(unique_models):
        if cancel_event and cancel_event.is_set():
            raise JobCancelledError("Người dùng đã hủy tác vụ.")
        try:
            if m_idx > 0:
                report(stage_status, base_pct, f"{pass_label}: chuyển sang model dự phòng {model_name}...")
            parsed = _call_json_interaction(
                client=client,
                model_name=model_name,
                input_blocks=input_blocks,
                schema=schema,
                pass_label=pass_label,
                base_pct=base_pct,
                max_pct=max_pct,
                report=report,
                stage_status=stage_status,
                cancel_event=cancel_event,
            )
            return parsed, model_name
        except JobCancelledError:
            raise
        except Exception as exc:
            last_err = exc
            if not _is_retryable_error(exc) and not isinstance(exc, json.JSONDecodeError):
                raise
            if m_idx + 1 < len(unique_models):
                time.sleep(1.0)

    raise RuntimeError(
        f"Tất cả model Gemini ({', '.join(unique_models)}) đều gặp lỗi tạm thời. Chi tiết cuối: {last_err}"
    )


def _build_characters(raw_chars: list[dict[str, Any]]) -> list[Character]:
    characters: list[Character] = []
    seen: set[str] = set()
    for idx, c in enumerate(raw_chars, start=1):
        cid = str(c.get("id") or f"CHAR_{idx}").strip()
        if cid in seen:
            continue
        seen.add(cid)
        gender = c.get("gender", "unknown")
        if gender not in ("male", "female", "child", "unknown"):
            gender = "unknown"
        age_group = c.get("age_group", "adult")
        if age_group not in ("child", "young", "adult", "elderly", "unknown"):
            age_group = "adult"
        characters.append(
            Character(
                id=cid,
                name=str(c.get("name") or f"Nhân vật {idx}").strip(),
                gender=gender,
                age_group=age_group,
                appearance=str(c.get("appearance") or "").strip(),
                personality=str(c.get("personality") or "").strip(),
                voice_description=str(c.get("voice_description") or "").strip(),
            )
        )
    return characters


def merge_global_characters(
    existing: list[Character],
    incoming: list[Character],
) -> list[Character]:
    """
    Merges newly discovered characters from a video chunk into the Global Character Roster,
    preserving existing IDs & enriching empty metadata so characters remain 100% consistent
    across a 30-60+ minute film.
    """
    merged = [c.model_copy(deep=True) for c in existing]
    by_id = {c.id: c for c in merged}
    for inc in incoming:
        if inc.id in by_id:
            cur = by_id[inc.id]
            if cur.gender == "unknown" and inc.gender != "unknown":
                cur.gender = inc.gender
            if not cur.appearance and inc.appearance:
                cur.appearance = inc.appearance
            if not cur.voice_description and inc.voice_description:
                cur.voice_description = inc.voice_description
        else:
            clone = inc.model_copy(deep=True)
            merged.append(clone)
            by_id[clone.id] = clone
    return merged


def _format_existing_cast_prompt(existing_characters: list[Character]) -> str:
    if not existing_characters:
        return ""
    lines = ["HỒ SƠ NHÂN VẬT TOÀN PHIM ĐÃ PHÁT HIỆN TỪ CÁC KHÚC TRƯỚC (BẮT BUỘC DÙNG LẠI ĐÚNG ID):"]
    for c in existing_characters:
        lines.append(
            f"- {c.id}: {c.name} | giới tính={c.gender}, độ tuổi={c.age_group} | ngoại hình/giọng: {c.appearance or c.voice_description}"
        )
    lines.append(
        f"QUY TẮC ĐỒNG BỘ NHÂN VẬT: Nếu người nói trong khúc này là nhân vật ĐÃ CÓ ở trên, BẮT BUỘC giữ nguyên đúng mã `{existing_characters[0].id}`, ... "
        f"KHÔNG tạo ID trùng! Chỉ tạo mã mới (tiếp theo CHAR_{len(existing_characters) + 1}, ...) khi thực sự xuất hiện nhân vật MỚI chưa có trong danh sách trên.\n"
    )
    return "\n".join(lines)


def _merge_locked_asr_and_translations(
    asr_segments: list[dict[str, Any]],
    stage2_json: dict[str, Any],
    clip_duration_sec: float,
    time_offset_sec: float,
    existing_characters: list[Character],
    client: genai.Client,
    model_name: str,
    style_desc: str,
) -> tuple[str, list[Character], list[DialogueSegment], int]:
    summary = str(stage2_json.get("analysis_summary", "")).strip()
    incoming_chars = _build_characters(stage2_json.get("characters", []) or [])
    characters = merge_global_characters(existing_characters, incoming_chars)
    char_id_set = {c.id for c in characters}
    if not characters:
        characters = [
            Character(
                id="CHAR_1",
                name="Nhân vật 1",
                gender="unknown",
                age_group="adult",
                appearance="Tự động tạo",
                voice_description="Clear natural Vietnamese speaker",
            )
        ]
        char_id_set = {"CHAR_1"}

    trans_by_id: dict[int, dict[str, Any]] = {}
    for item in stage2_json.get("translations", []) or []:
        try:
            tid = int(item.get("id"))
            trans_by_id[tid] = item
        except Exception:
            continue

    missing_asr = [
        seg
        for seg in asr_segments
        if seg["id"] not in trans_by_id
    ]
    patched_count = 0
    if missing_asr:
        patch_lines = "\n".join(
            f"#{s['id']} [{_fmt_mmss(s['start_sec'])} - {_fmt_mmss(s['end_sec'])}] ({s['acoustic_speaker']}): {s['zh_text']}"
            for s in missing_asr
        )
        char_list = ", ".join(f"{c.id} ({c.name}, {c.gender})" for c in characters)
        patch_prompt = (
            f"Dịch ĐẦY ĐỦ tất cả các câu tiếng Trung sau sang tiếng Việt theo phong cách: {style_desc}\n"
            f"Danh sách nhân vật hiện có: {char_list}.\n"
            f"Tuyệt đối không bỏ sót câu nào:\n{patch_lines}"
        )
        try:
            resp = client.interactions.create(
                model=model_name,
                timeout=60.0,
                input=patch_prompt,
                generation_config={"thinking_level": MODEL_THINKING_LEVEL.get(model_name, "low")},
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": MISSING_PATCH_SCHEMA,
                },
                stream=False,
            )
            patch_json = _extract_json(resp.output_text or "{}")
            for item in patch_json.get("translations", []) or []:
                try:
                    tid = int(item.get("id"))
                    if str(item.get("vi_text", "")).strip():
                        trans_by_id[tid] = item
                        patched_count += 1
                except Exception:
                    continue
        except Exception:
            pass

    segments: list[DialogueSegment] = []
    for asr in asr_segments:
        tr = trans_by_id.get(asr["id"], {})
        # If Stage 2 explicitly marked vi_text == "" (e.g. background song lyrics), skip dubbing over the song!
        if asr["id"] in trans_by_id and not str(tr.get("vi_text", "")).strip():
            continue
        speaker_id = str(tr.get("speaker_id") or "").strip()
        if speaker_id not in char_id_set:
            speaker_id = characters[0].id
        zh_text = str(tr.get("zh_text") or asr["zh_text"]).strip()
        vi_text = str(tr.get("vi_text") or zh_text).strip()
        emotion = str(tr.get("emotion_style") or "natural conversational").strip()
        segments.append(
            DialogueSegment(
                id=len(segments) + 1,
                speaker_id=speaker_id,
                start_sec=round(float(asr["start_sec"]) + time_offset_sec, 2),
                end_sec=round(float(asr["end_sec"]) + time_offset_sec, 2),
                zh_text=zh_text,
                vi_text=vi_text,
                emotion_style=emotion,
            )
        )

    added_extra = 0
    for extra in stage2_json.get("missed_lines", []) or []:
        vi_txt = str(extra.get("vi_text") or "").strip()
        zh_txt = str(extra.get("zh_text") or "").strip()
        if not vi_txt:
            continue
        s0 = parse_timestamp_to_sec(extra.get("start_time"), clip_duration_sec)
        e0 = parse_timestamp_to_sec(extra.get("end_time"), clip_duration_sec)
        if clip_duration_sec > 0:
            if s0 >= clip_duration_sec - 0.25:
                continue
            e0 = min(clip_duration_sec, max(s0 + 0.5, e0))
        abs_s = round(s0 + time_offset_sec, 2)
        abs_e = round(e0 + time_offset_sec, 2)
        overlaps = any(min(abs_e, seg.end_sec) - max(abs_s, seg.start_sec) > 0.35 for seg in segments)
        if overlaps:
            continue
        spk = str(extra.get("speaker_id") or characters[0].id).strip()
        if spk not in char_id_set:
            spk = characters[0].id
        segments.append(
            DialogueSegment(
                id=len(segments) + 1,
                speaker_id=spk,
                start_sec=abs_s,
                end_sec=abs_e,
                zh_text=zh_txt,
                vi_text=vi_txt,
                emotion_style=str(extra.get("emotion_style") or "natural conversational").strip(),
            )
        )
        added_extra += 1

    segments.sort(key=lambda s: (s.start_sec, s.end_sec))
    return summary, characters, segments, added_extra + patched_count


def _normalize_video_only_result(
    raw: dict[str, Any],
    clip_duration_sec: float,
    time_offset_sec: float,
    existing_characters: list[Character],
) -> tuple[str, list[Character], list[DialogueSegment]]:
    summary = str(raw.get("analysis_summary", "")).strip()
    incoming = _build_characters(raw.get("characters", []) or [])
    characters = merge_global_characters(existing_characters, incoming)
    char_id_set = {c.id for c in characters}

    parsed_segs: list[DialogueSegment] = []
    for s in raw.get("segments", []) or []:
        vi_text = str(s.get("vi_text") or "").strip()
        zh_text = str(s.get("zh_text") or "").strip()
        if not vi_text and not zh_text:
            continue
        spk = str(s.get("speaker_id") or "").strip()
        if spk not in char_id_set:
            if not spk:
                spk = f"CHAR_{len(characters) + 1}"
            char_id_set.add(spk)
            characters.append(
                Character(
                    id=spk,
                    name=f"Nhân vật {len(characters) + 1}",
                    gender="unknown",
                    age_group="adult",
                    appearance="Tự động bổ sung",
                    voice_description="Clear natural Vietnamese speaker",
                )
            )
        start = parse_timestamp_to_sec(s.get("start_time") if "start_time" in s else s.get("start_sec"), clip_duration_sec)
        end = parse_timestamp_to_sec(s.get("end_time") if "end_time" in s else s.get("end_sec"), clip_duration_sec)
        if clip_duration_sec > 0:
            start = min(start, max(0.0, clip_duration_sec - 0.5))
            end = min(end, clip_duration_sec)
        if end <= start + 0.25:
            end = min(clip_duration_sec if clip_duration_sec > 0 else start + 1.5, start + 1.5)
        parsed_segs.append(
            DialogueSegment(
                id=0,
                speaker_id=spk,
                start_sec=round(start + time_offset_sec, 2),
                end_sec=round(end + time_offset_sec, 2),
                zh_text=zh_text,
                vi_text=vi_text or zh_text,
                emotion_style=str(s.get("emotion_style") or "natural conversational").strip(),
            )
        )

    parsed_segs.sort(key=lambda x: (x.start_sec, x.end_sec))
    return summary, characters, parsed_segs


def _analyze_single_clip(
    api_key: str,
    client: genai.Client,
    audio_path: Path,
    video_proxy_path: Path,
    clip_duration_sec: float,
    time_offset_sec: float,
    existing_characters: list[Character],
    analysis_model: str,
    style_desc: str,
    label_prefix: str,
    pct_start: int,
    pct_end: int,
    report: Callable[[str, int, str], None],
    cancel_event: Optional[threading.Event] = None,
) -> tuple[str, list[Character], list[DialogueSegment], str]:
    """
    Analyzes one bounded clip (up to ~5 min) using:
      Stage 1: Gemini 3.5 Transcribe on audio_path -> locked word timestamps
      Stage 2: Multimodal Gemini Video on video_proxy_path -> visual gender/character casting + 1-to-1 translation
    Returns (summary, updated_global_characters, shifted_segments, audit_note).
    """
    pct_span = max(4, pct_end - pct_start)
    asr_pct = pct_start + int(pct_span * 0.15)
    vid_pct = pct_start + int(pct_span * 0.45)

    asr_segments: list[dict[str, Any]] = []
    asr_note = ""
    try:
        asr_segments = _transcribe_audio_file_with_timestamps(
            api_key=api_key,
            audio_path=audio_path,
            clip_duration_sec=clip_duration_sec,
            label_prefix=label_prefix,
            base_pct=asr_pct,
            report=report,
            cancel_event=cancel_event,
        )
        if asr_segments:
            asr_note = f"ASR bắt đủ {len(asr_segments)} câu"
    except JobCancelledError:
        raise
    except Exception as asr_exc:
        asr_note = f"Bỏ qua ASR ({str(asr_exc)[:60]})"

    if cancel_event and cancel_event.is_set():
        raise JobCancelledError("Người dùng đã hủy tác vụ.")

    mime_type, _ = mimetypes.guess_type(str(video_proxy_path))
    if not mime_type or not mime_type.startswith("video/"):
        mime_type = "video/mp4"

    uploaded_video = None
    try:
        report("analyzing", vid_pct, f"{label_prefix}Đang tải hình ảnh lên Gemini để nhận diện giới tính nhân vật & dịch...")
        for up_attempt in range(1, 4):
            if cancel_event and cancel_event.is_set():
                raise JobCancelledError("Người dùng đã hủy tác vụ.")
            try:
                uploaded_video = client.files.upload(file=str(video_proxy_path), config={"mime_type": mime_type})
                break
            except Exception as exc:
                if up_attempt >= 3 or not _is_retryable_error(exc):
                    raise
                time.sleep(2.0 * up_attempt)

        if uploaded_video is None:
            raise RuntimeError("Không thể tải clip video lên Gemini Files API.")

        wait_ticks = 0
        while not uploaded_video.state or uploaded_video.state.name != "ACTIVE":
            if cancel_event and cancel_event.is_set():
                raise JobCancelledError("Người dùng đã hủy tác vụ.")
            if uploaded_video.state and uploaded_video.state.name == "FAILED":
                raise RuntimeError("Gemini xử lý file video thất bại.")
            wait_ticks += 1
            time.sleep(2)
            uploaded_video = client.files.get(name=uploaded_video.name)

        cast_memory_block = _format_existing_cast_prompt(existing_characters)

        if asr_segments:
            transcript_lines = "\n".join(
                f"#{s['id']} [{_fmt_mmss(s['start_sec'])} -> {_fmt_mmss(s['end_sec'])}] "
                f"(thời lượng {max(0.4, s['end_sec'] - s['start_sec']):.1f}s, gợi ý giọng: {s['acoustic_speaker']}): {s['zh_text']}"
                for s in asr_segments
            )

            stage2_prompt = f"""Bạn là đạo diễn lồng tiếng chuyên nghiệp cho video Trung Quốc sang tiếng Việt.
Đoạn clip này dài {_fmt_mmss(clip_duration_sec)} ({clip_duration_sec:.1f} giây).
{cast_memory_block}
Dưới đây là TOÀN BỘ {len(asr_segments)} câu thoại đã được máy bóc tách chính xác theo sóng âm (KHÔNG ĐƯỢC BỎ SÓT BẤT KỲ ID NÀO TỪ #1 ĐẾN #{len(asr_segments)}):
{transcript_lines}

NHIỆM VỤ CỦA BẠN:
1. XEM KỸ VIDEO VÀ NGHE KỸ ÂM THANH GỐC ĐỂ XÁC ĐỊNH ĐÚNG SỐ LƯỢNG NHÂN VẬT & GIỚI TÍNH NAM/NỮ (`characters`):
   - Quan sát khuôn mặt, khẩu hình, bối cảnh KẾT HỢP NGHE KỸ TÔNG GIỌNG THẬT (cao/trầm, nam/nữ/trẻ em) để lập đúng danh sách nhân vật có lời nói.
   - PHÂN BIỆT RÕ GIỚI TÍNH `gender` (`"male"` cho Nam, `"female"` cho Nữ, `"child"` cho Trẻ em/nhân vật nhí giọng cao): TUYỆT ĐỐI không gán bừa tất cả là `"male"` hay `"unknown"`.
   - Điền rõ `gender`, `age_group`, `appearance`, và `voice_description` (tiếng Anh ngắn gọn nêu rõ male/female/child và độ trầm/cao) cho từng nhân vật.
2. DỊCH ĐẦY ĐỦ 1-1 TẤT CẢ {len(asr_segments)} CÂU (`translations`):
   - Trả về ĐỦ {len(asr_segments)} phần tử có `id` từ 1 đến {len(asr_segments)}.
   - KIỂM TRA KỸ LOGIC LỜI THOẠI & KHẨU HÌNH KHI GÁN `speaker_id`: Đọc kỹ ngữ cảnh câu nói (ai đang gọi ai, ai là shipper/khách hàng/sư phụ/đệ tử) để tuyệt đối KHÔNG gán nhầm câu của nhân vật A sang nhân vật B (khiến 1 nhân vật bị đổi giọng giữa chừng). Tái sử dụng đúng mã `CHAR_X` cũ nếu là nhân vật đã có ở các khúc trước.
   - LỜI HÁT NHẠC NỀN: Nếu một câu trong danh sách ASR thực chất chỉ là lời bài hát nhạc nền (BGM singing, không phải nhân vật thoại), hãy đặt `vi_text: ""` (chuỗi rỗng) để giữ nguyên bài hát gốc, không lồng tiếng đè lên nhạc!
   - Nếu bản chép lời ASR có từ tiếng Trung bị nghe nhầm (so với phụ đề cứng trên màn hình), hãy sửa chuẩn lại vào `zh_text`.
   - Dịch `vi_text` sang tiếng Việt theo phong cách: {style_desc}
   - Độ dài câu tiếng Việt phải cân đối tự nhiên (~4–5 tiếng/giây) vừa khớp với thời lượng của từng câu.
3. KIỂM TRA BỔ SUNG (`missed_lines`):
   - Chỉ điền vào `missed_lines` nếu trong đoạn clip này có câu nói thực sự mà danh sách {len(asr_segments)} câu trên bị sót hoàn toàn (dùng `MM:SS.s` nhỏ hơn `{_fmt_mmss(clip_duration_sec)}`).

Trả về JSON đúng schema."""

            stage2_json, used_model = _call_interaction_with_fallback(
                client=client,
                primary_model=analysis_model,
                input_blocks=[
                    {"type": "video", "uri": uploaded_video.uri, "mime_type": uploaded_video.mime_type},
                    {"type": "text", "text": stage2_prompt},
                ],
                schema=TRANSLATE_LOCKED_SCHEMA,
                pass_label=f"{label_prefix}Nhận diện nhân vật & dịch đủ {len(asr_segments)} câu",
                base_pct=vid_pct + 2,
                max_pct=pct_end,
                report=report,
                stage_status="verifying",
                cancel_event=cancel_event,
            )

            summary, updated_chars, segs, patched = _merge_locked_asr_and_translations(
                asr_segments=asr_segments,
                stage2_json=stage2_json,
                clip_duration_sec=clip_duration_sec,
                time_offset_sec=time_offset_sec,
                existing_characters=existing_characters,
                client=client,
                model_name=used_model,
                style_desc=style_desc,
            )
            note = f"{asr_note}; {used_model} dịch {len(segs)} câu" + (f" (bổ sung {patched})" if patched else "")
            return summary, updated_chars, segs, note

        # Fallback video-only if ASR returned 0 words (e.g. silent/music-only chunk)
        fallback_prompt = f"""Bạn là đạo diễn lồng tiếng Trung → Việt. Đoạn clip này dài {_fmt_mmss(clip_duration_sec)}.
{cast_memory_block}
Hãy xem & nghe từ 00:00.0 đến {_fmt_mmss(clip_duration_sec)}. Nếu đoạn này hoàn toàn không có lời thoại (chỉ có nhạc nền), trả về `segments: []`.
Nếu có lời thoại, liệt kê đúng nhân vật (`gender`: male/female/child rõ ràng) và TẤT CẢ lời thoại với mốc `start_time`/`end_time` định dạng `MM:SS.s` nhỏ hơn `{_fmt_mmss(clip_duration_sec)}`.
Phong cách dịch: {style_desc}"""

        raw_json, used_model = _call_interaction_with_fallback(
            client=client,
            primary_model=analysis_model,
            input_blocks=[
                {"type": "video", "uri": uploaded_video.uri, "mime_type": uploaded_video.mime_type},
                {"type": "text", "text": fallback_prompt},
            ],
            schema=VIDEO_ONLY_SCHEMA,
            pass_label=f"{label_prefix}Phân tích video đa phương thức",
            base_pct=vid_pct + 2,
            max_pct=pct_end,
            report=report,
            stage_status="analyzing",
            cancel_event=cancel_event,
        )
        summary, updated_chars, segs = _normalize_video_only_result(
            raw_json, clip_duration_sec, time_offset_sec, existing_characters
        )
        return summary, updated_chars, segs, f"{asr_note}; {used_model} tìm thấy {len(segs)} câu"
    finally:
        if uploaded_video is not None:
            try:
                client.files.delete(name=uploaded_video.name)
            except Exception:
                pass


def _finalize_global_cast_and_segments(
    characters: list[Character],
    segments: list[DialogueSegment],
    duration_sec: float,
    tts_engine: str,
) -> tuple[list[Character], list[DialogueSegment]]:
    # Sort chronologically, clamp safely inside video duration, and deduplicate boundary repeats
    segments.sort(key=lambda s: (s.start_sec, s.end_sec))
    deduped: list[DialogueSegment] = []
    for seg in segments:
        if duration_sec > 0:
            seg.start_sec = round(max(0.0, min(seg.start_sec, max(0.0, duration_sec - 0.35))), 2)
            seg.end_sec = round(min(duration_sec, max(seg.start_sec + 0.3, seg.end_sec)), 2)
        if deduped:
            prev = deduped[-1]
            if abs(seg.start_sec - prev.start_sec) < 0.35 and seg.vi_text.strip() == prev.vi_text.strip():
                continue
        seg.id = len(deduped) + 1
        deduped.append(seg)

    if deduped:
        used_speakers = {s.speaker_id for s in deduped}
        used_chars = [c for c in characters if c.id in used_speakers]
        if used_chars:
            characters = used_chars

    characters = assign_distinct_voices(characters, tts_engine=tts_engine, preserve_existing=False)
    return characters, deduped


def analyze_chinese_video(
    video_path: str,
    duration_sec: float,
    api_key: Optional[str] = None,
    analysis_model: str = "gemini-3.5-flash-lite",
    translation_style: str = "natural_dub",
    enable_verification_pass: bool = True,
    tts_engine: str = "gemini_flash",
    reset_checkpoints: bool = False,
    on_progress: Optional[Callable[[str, int, str], None]] = None,
    on_partial_save: Optional[Callable[[list[Character], list[DialogueSegment]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> tuple[str, str, list[Character], list[DialogueSegment]]:
    """
    Universal Chinese Video Analyzer supporting BOTH short clips (<= 5 min) AND long films (30-60+ min):
      - <= 5 min: Single-pass Gemini 3.5 Transcribe + Gemini Video visual casting & 1-to-1 translation.
      - > 5 min:  Auto-splits into 4.5-min chunks with Global Character Memory (consistent voices across
                  minute 1 to minute 60) and per-chunk persistent checkpoints for instant resume!
    """
    key = resolve_api_key(api_key)
    client = genai.Client(
        api_key=key,
        http_options={"timeout": 95_000, "retry_options": {"attempts": 1}},
    )
    style_desc = STYLE_GUIDANCE.get(translation_style, STYLE_GUIDANCE["natural_dub"])

    def report(status: str, progress: int, msg: str) -> None:
        if on_progress:
            on_progress(status, progress, msg)

    src_path = Path(video_path)

    # ---------- PATH A: Short / Medium Video (<= 5 minutes) ----------
    if duration_sec <= LONG_VIDEO_THRESHOLD_SEC:
        report("analyzing", 6, "Đang tách âm thanh & tạo bản xem nhẹ để gửi lên Gemini...")
        asr_audio = _extract_audio_for_asr(video_path)
        upload_video_str, temp_proxy = _create_analysis_proxy(video_path)
        try:
            summary, chars, segs, note = _analyze_single_clip(
                api_key=key,
                client=client,
                audio_path=asr_audio,
                video_proxy_path=Path(upload_video_str),
                clip_duration_sec=duration_sec,
                time_offset_sec=0.0,
                existing_characters=[],
                analysis_model=analysis_model,
                style_desc=style_desc,
                label_prefix="",
                pct_start=10,
                pct_end=92,
                report=report,
                cancel_event=cancel_event,
            )
            report("verifying", 95, "Đang hoàn thiện phân bổ giọng Nam/Nữ riêng biệt...")
            chars, segs = _finalize_global_cast_and_segments(chars, segs, duration_sec, tts_engine)
            audit_report = f"{note}. Tổng {len(chars)} nhân vật, {len(segs)} câu thoại chuẩn mốc giây."
            return summary, audit_report, chars, segs
        finally:
            if asr_audio.exists():
                asr_audio.unlink(missing_ok=True)
            if temp_proxy and temp_proxy.exists():
                temp_proxy.unlink(missing_ok=True)

    # ---------- PATH B: Long Video (> 5 minutes, e.g. 10-60+ min) ----------
    total_chunks = max(2, int(math.ceil(duration_sec / CHUNK_DURATION_SEC)))
    checkpoint_file = src_path.parent / "analysis_chunks.json"
    chunks_tmp_dir = src_path.parent / "_chunks_tmp"
    chunks_tmp_dir.mkdir(parents=True, exist_ok=True)

    if reset_checkpoints and checkpoint_file.exists():
        checkpoint_file.unlink(missing_ok=True)

    checkpoint: dict[str, Any] = {
        "chunk_duration_sec": CHUNK_DURATION_SEC,
        "total_chunks": total_chunks,
        "completed_chunks": {},
        "global_characters": [],
    }
    if checkpoint_file.exists():
        try:
            loaded = json.loads(checkpoint_file.read_text(encoding="utf-8"))
            if loaded.get("total_chunks") == total_chunks:
                checkpoint = loaded
        except Exception:
            pass

    global_characters: list[Character] = [
        Character.model_validate(c) for c in checkpoint.get("global_characters", [])
    ]
    completed_chunks: dict[str, Any] = checkpoint.get("completed_chunks", {})

    resumed_count = len(completed_chunks)
    if resumed_count > 0:
        report(
            "analyzing",
            max(5, int((resumed_count / total_chunks) * 90)),
            f"Video dài {_fmt_mmss(duration_sec)} ({total_chunks} khúc): khôi phục {resumed_count}/{total_chunks} khúc đã lưu, tiếp tục từ khúc {resumed_count + 1}...",
        )
    else:
        report(
            "analyzing",
            4,
            f"Video dài {_fmt_mmss(duration_sec)} → Tự động chia {total_chunks} khúc (4.5 phút/khúc) để dịch chuẩn & đồng bộ nhân vật xuyên suốt...",
        )

    for idx in range(total_chunks):
        if cancel_event and cancel_event.is_set():
            raise JobCancelledError("Người dùng đã hủy tác vụ (tiến độ các khúc đã hoàn thành vẫn được lưu!).")

        chunk_key = str(idx)
        pct_start = 4 + int((idx / total_chunks) * 88)
        pct_end = 4 + int(((idx + 1) / total_chunks) * 88)

        if chunk_key in completed_chunks:
            continue

        chunk_start = idx * CHUNK_DURATION_SEC
        chunk_dur = min(CHUNK_DURATION_SEC, max(1.0, duration_sec - chunk_start))
        time_range_str = f"{_fmt_mmss(chunk_start)}–{_fmt_mmss(chunk_start + chunk_dur)}"
        label_prefix = f"[Khúc {idx + 1}/{total_chunks} | {time_range_str}] "

        report("analyzing", pct_start, f"{label_prefix}Đang cắt khúc âm thanh & video nhẹ bằng FFmpeg...")
        chunk_audio = chunks_tmp_dir / f"chunk_{idx:03d}.mp3"
        chunk_video = chunks_tmp_dir / f"chunk_{idx:03d}.mp4"

        try:
            final_audio, final_video = extract_media_chunk(
                video_path=src_path,
                start_sec=chunk_start,
                chunk_duration_sec=chunk_dur,
                out_audio_mp3=chunk_audio,
                out_video_proxy=chunk_video,
            )
            summary_c, global_characters, segs_c, note_c = _analyze_single_clip(
                api_key=key,
                client=client,
                audio_path=final_audio,
                video_proxy_path=final_video,
                clip_duration_sec=chunk_dur,
                time_offset_sec=chunk_start,
                existing_characters=global_characters,
                analysis_model=analysis_model,
                style_desc=style_desc,
                label_prefix=label_prefix,
                pct_start=pct_start + 1,
                pct_end=pct_end,
                report=report,
                cancel_event=cancel_event,
            )

            completed_chunks[chunk_key] = {
                "summary": summary_c,
                "segments": [s.model_dump() for s in segs_c],
                "audit": note_c,
            }
            checkpoint["completed_chunks"] = completed_chunks
            checkpoint["global_characters"] = [c.model_dump() for c in global_characters]
            checkpoint_file.write_text(json.dumps(checkpoint, ensure_ascii=False, indent=2), encoding="utf-8")

            if on_partial_save:
                all_partial_segs: list[DialogueSegment] = []
                for ck in sorted(completed_chunks.keys(), key=int):
                    all_partial_segs.extend(
                        DialogueSegment.model_validate(s) for s in completed_chunks[ck].get("segments", [])
                    )
                on_partial_save(global_characters, all_partial_segs)
        finally:
            for tmp_f in (chunk_audio, chunk_audio.with_suffix(".wav"), chunk_video):
                if tmp_f.exists():
                    tmp_f.unlink(missing_ok=True)

    # Combine all chunks cleanly
    report("verifying", 95, f"Đang ghép trọn bộ {total_chunks} khúc & gán giọng Nam/Nữ riêng biệt xuyên suốt phim...")
    all_segments: list[DialogueSegment] = []
    summaries: list[str] = []
    for ck in sorted(completed_chunks.keys(), key=int):
        chunk_data = completed_chunks[ck]
        if chunk_data.get("summary"):
            summaries.append(chunk_data["summary"])
        all_segments.extend(DialogueSegment.model_validate(s) for s in chunk_data.get("segments", []))

    final_chars, final_segs = _finalize_global_cast_and_segments(
        global_characters, all_segments, duration_sec, tts_engine
    )

    # Clean up checkpoint & temp dir once 100% completed
    try:
        checkpoint_file.unlink(missing_ok=True)
        chunks_tmp_dir.rmdir()
    except Exception:
        pass

    final_summary = summaries[0] if summaries else f"Video dài {_fmt_mmss(duration_sec)} đã xử lý hoàn tất {total_chunks} khúc."
    audit_report = (
        f"Chế độ video dài: đã xử lý đủ {total_chunks}/{total_chunks} khúc (4.5 phút/khúc) "
        f"với bộ nhớ nhân vật xuyên suốt → {len(final_chars)} nhân vật, {len(final_segs)} câu thoại khớp thời gian."
    )
    return final_summary, audit_report, final_chars, final_segs
