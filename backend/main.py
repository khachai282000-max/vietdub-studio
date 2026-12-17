from __future__ import annotations

import hashlib
import os
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .audio_video_engine import (
    get_ffmpeg_exe,
    mix_timeline_and_render,
    prepare_fitted_clip,
    probe_video,
    write_srt_file,
)
from .auth import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_DAYS,
    authenticate_user,
    change_own_password,
    create_user,
    delete_user_admin,
    get_user_by_session_token,
    init_auth_db,
    list_all_users,
    revoke_session,
    update_user_admin,
)
from .gemini_analyzer import JobCancelledError, analyze_chinese_video
from .models import (
    AdminCreateUserRequest,
    AdminUpdateUserRequest,
    AnalyzeRequest,
    ChangePasswordRequest,
    Character,
    DesignVoiceRequest,
    DialogueSegment,
    DubRequest,
    LoginRequest,
    ProjectState,
    ProjectUpdateRequest,
    RegisterRequest,
    VoicePreviewRequest,
)
from .storage import (
    BASE_DIR,
    delete_project,
    get_clips_dir,
    get_previews_dir,
    get_project_dir,
    list_projects,
    load_project,
    save_project,
)
from .tts_engine import design_custom_voice, synthesize_line
from .voices import assign_distinct_voices, find_duplicate_voices, get_voice_catalog

load_dotenv(BASE_DIR / ".env")
_AUTH_BOOT = init_auth_db()

app = FastAPI(
    title="China-to-Vietnam Dubbing Studio",
    description="Web lồng tiếng video Trung Quốc sang tiếng Việt — khớp nhân vật, khớp lời, không sót câu, giọng riêng biệt.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def require_user(request: Request) -> dict[str, Any]:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    user = get_user_by_session_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="Vui lòng đăng nhập để sử dụng hệ thống.")
    return user


def require_admin(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Chỉ tài khoản Quản trị viên (Admin) mới có quyền này.")
    return user


def _can_access_project(state: ProjectState, user: dict[str, Any]) -> bool:
    if user.get("role") == "admin":
        return True
    return state.owner_id is not None and state.owner_id == user["id"]


def _load_owned_project(project_id: str, user: dict[str, Any]) -> ProjectState:
    state = load_project(project_id)
    if not state:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")
    # Legacy projects created before auth default to Admin ownership
    if state.owner_id is None:
        state.owner_id = _AUTH_BOOT["admin_id"]
        state.owner_username = _AUTH_BOOT["admin_username"]
        save_project(state)
    if not _can_access_project(state, user):
        raise HTTPException(status_code=403, detail="Bạn không có quyền truy cập dự án của người dùng khác.")
    return state

FRONTEND_DIR = BASE_DIR / "frontend"
_ACTIVE_JOBS: dict[str, threading.Thread] = {}
_CANCEL_EVENTS: dict[str, threading.Event] = {}
_JOB_LOCK = threading.Lock()
_IN_PROGRESS_STATES = {"analyzing", "verifying", "designing_voices", "synthesizing", "mixing"}


def _sanitize_filename(name: str) -> str:
    base = Path(name or "video.mp4").name
    cleaned = re.sub(r"[^a-zA-Z0-9._\-\u00C0-\u1EF9\u4E00-\u9FFF ]+", " ", base)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or "video.mp4"


def _clip_cache_key(
    seg: DialogueSegment,
    char: Character,
    tts_engine: str,
    eff_voice: str = "",
    eff_pitch: str = "",
    eff_rate: str = "",
) -> str:
    v = eff_voice or char.voice_id
    p = eff_pitch or char.edge_pitch
    r = eff_rate or char.edge_rate
    payload = f"v2|{tts_engine}|{char.gender}|{v}|{p}|{r}|{seg.emotion_style}|{seg.vi_text.strip()}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


_UNSET = object()


def _update_state(
    project_id: str,
    status: str | None = None,
    progress: int | None = None,
    status_message: str | None = None,
    error: Any = _UNSET,
    **kwargs: Any,
) -> ProjectState:
    state = load_project(project_id)
    if not state:
        raise RuntimeError(f"Không tìm thấy dự án {project_id}")
    if status is not None:
        state.status = status  # type: ignore[assignment]
    if progress is not None:
        state.progress = max(0, min(100, progress))
    if status_message is not None:
        state.status_message = status_message
    if error is not _UNSET:
        state.error = error
    for k, v in kwargs.items():
        setattr(state, k, v)
    save_project(state)
    if status is not None or status_message is not None or error not in (_UNSET, None):
        print(
            f"[VietDub][{project_id}] status={state.status} progress={state.progress}% msg={state.status_message}"
            + (f" err={state.error}" if state.error else ""),
            flush=True,
        )
    return state


def _run_analysis_job(project_id: str, req: AnalyzeRequest, cancel_event: threading.Event) -> None:
    try:
        state = load_project(project_id)
        if not state:
            return
        state.status = "analyzing"
        state.progress = 5
        state.error = None
        state.status_message = "Đang khởi động quy trình phân tích video đa phương thức..."
        save_project(state)

        def on_progress(st: str, pct: int, msg: str) -> None:
            if not cancel_event.is_set():
                _update_state(project_id, status=st, progress=pct, status_message=msg)

        def on_partial_save(partial_chars: list[Character], partial_segs: list[DialogueSegment]) -> None:
            if not cancel_event.is_set():
                _update_state(project_id, characters=partial_chars, segments=partial_segs)

        summary, audit_report, characters, segments = analyze_chinese_video(
            video_path=state.video_path,
            duration_sec=state.duration_sec,
            api_key=req.api_key,
            analysis_model=req.analysis_model,
            translation_style=req.translation_style,
            enable_verification_pass=req.enable_verification_pass,
            tts_engine=req.tts_engine,
            reset_checkpoints=req.reset_checkpoints,
            on_progress=on_progress,
            on_partial_save=on_partial_save,
            cancel_event=cancel_event,
        )

        if cancel_event.is_set():
            raise JobCancelledError("Người dùng đã hủy tác vụ.")

        # Optional: auto-design bespoke Gemini 3.8 Vietnamese voices per character
        if req.auto_design_voices and req.tts_engine in ("gemini_flash", "gemini_lite"):
            _update_state(
                project_id,
                status="designing_voices",
                progress=94,
                status_message=f"Đang thiết kế giọng tiếng Việt riêng biệt cho {len(characters)} nhân vật...",
            )
            previews_dir = get_previews_dir()
            for idx, ch in enumerate(characters, start=1):
                if cancel_event.is_set():
                    raise JobCancelledError("Người dùng đã hủy tác vụ.")
                try:
                    desc = ch.voice_description or f"{ch.age_group} {ch.gender} Vietnamese character ({ch.name})"
                    vid, _ = design_custom_voice(
                        api_key=req.api_key,
                        display_name=f"{ch.name} ({project_id[:6]})",
                        gender=ch.gender if ch.gender in ("male", "female") else "neutral",
                        prompt_description=desc,
                        tts_engine=req.tts_engine,
                        preview_out_path=previews_dir / f"designed_{project_id}_{ch.id}.wav",
                    )
                    ch.voice_id = vid
                    ch.voice_source = "designed"
                except Exception:
                    # Keep the already-assigned unique prebuilt voice on fallback
                    pass

        _update_state(
            project_id,
            status="analyzed",
            progress=100,
            status_message=(
                f"Phân tích hoàn tất: phát hiện {len(characters)} nhân vật và {len(segments)} câu thoại "
                "(đã gán giọng riêng biệt cho từng nhân vật)."
            ),
            error=None,
            analysis_summary=summary,
            audit_report=audit_report,
            characters=characters,
            segments=segments,
        )
    except JobCancelledError:
        cur = load_project(project_id)
        fallback_status = "analyzed" if (cur and cur.segments) else "uploaded"
        _update_state(
            project_id,
            status=fallback_status,
            progress=0,
            status_message="Đã hủy tác vụ theo yêu cầu.",
            error=None,
        )
    except Exception as exc:
        _update_state(
            project_id,
            status="error",
            progress=0,
            status_message="Phân tích video thất bại.",
            error=str(exc),
        )
    finally:
        with _JOB_LOCK:
            _ACTIVE_JOBS.pop(project_id, None)
            _CANCEL_EVENTS.pop(project_id, None)


def _run_dubbing_job(project_id: str, req: DubRequest, cancel_event: threading.Event) -> None:
    try:
        state = load_project(project_id)
        if not state:
            return
        if not state.segments:
            raise ValueError("Chưa có lời thoại nào để lồng tiếng. Hãy chạy phân tích video trước.")

        # Ensure every character has a strictly unique voice before synthesizing
        duplicates = find_duplicate_voices(state.characters)
        if duplicates:
            state.characters = assign_distinct_voices(
                state.characters,
                tts_engine=req.tts_engine,
                preserve_existing=True,
            )

        # Ensure voice IDs match the selected TTS engine
        for ch in state.characters:
            if req.tts_engine == "edge_free" and not ch.voice_id.startswith("vi-VN-"):
                state.characters = assign_distinct_voices(
                    state.characters,
                    tts_engine="edge_free",
                    preserve_existing=False,
                )
                break
            if req.tts_engine != "edge_free" and ch.voice_id.startswith("vi-VN-"):
                state.characters = assign_distinct_voices(
                    state.characters,
                    tts_engine=req.tts_engine,
                    preserve_existing=False,
                )
                break

        save_project(state)

        # Optional: design custom unique voices for characters not yet designed
        if req.auto_design_voices and req.tts_engine in ("gemini_flash", "gemini_lite"):
            _update_state(
                project_id,
                status="designing_voices",
                progress=8,
                status_message="Đang thiết kế giọng tiếng Việt riêng cho từng nhân vật (Gemini Voice Design)...",
                error=None,
            )
            previews_dir = get_previews_dir()
            for idx, ch in enumerate(state.characters, start=1):
                if ch.voice_source == "designed" and ch.voice_id.startswith("voice_"):
                    continue
                desc = ch.voice_description or f"{ch.age_group} {ch.gender} character named {ch.name}"
                vid, _ = design_custom_voice(
                    api_key=req.api_key,
                    display_name=f"{ch.name} ({project_id[:6]})",
                    gender=ch.gender if ch.gender in ("male", "female") else "neutral",
                    prompt_description=desc,
                    tts_engine=req.tts_engine,
                    preview_out_path=previews_dir / f"designed_{project_id}_{ch.id}.wav",
                )
                ch.voice_id = vid
                ch.voice_source = "designed"
                save_project(state)

        char_map = {c.id: c for c in state.characters}
        # Sort segments chronologically and re-index cleanly
        segments = sorted(state.segments, key=lambda s: (s.start_sec, s.id))
        total_segs = len(segments)
        clips_dir = get_clips_dir(project_id)

        _update_state(
            project_id,
            status="synthesizing",
            progress=12,
            status_message=f"Đang lồng tiếng {total_segs} câu thoại ({len(state.characters)} giọng riêng biệt)...",
            error=None,
        )

        # Step 1: Synthesize every single line with 100% VOICE IDENTITY CONSISTENCY
        # Rule: Every character MUST use ONE single voice engine from line 1 to the last line —
        # NEVER half Gemini + half Edge, and NEVER Edge mixed with random gTTS lines!
        edge_clone = assign_distinct_voices(
            [c.model_copy(deep=True) for c in state.characters],
            tts_engine="edge_free",
            preserve_existing=False,
        )
        edge_fallback_map = {c.id: (c.voice_id, c.edge_pitch, c.edge_rate) for c in edge_clone}

        def run_synthesis_pass(active_engine: str) -> tuple[dict[int, Path], list[str], bool]:
            """
            Runs a unified synthesis pass for ALL segments under ONE locked engine.
            Returns (raw_files_map, errors_list, should_switch_whole_video_to_edge).
            """
            files_map: dict[int, Path] = {}
            pass_errors: list[str] = []

            for idx, seg in enumerate(segments, start=1):
                if cancel_event.is_set():
                    raise JobCancelledError("Người dùng đã hủy tác vụ.")
                ch = char_map.get(seg.speaker_id)
                if not ch:
                    raise ValueError(f"Câu #{seg.id} có speaker_id '{seg.speaker_id}' không tồn tại.")

                def report_line_status(msg: str) -> None:
                    if not cancel_event.is_set():
                        _update_state(
                            project_id,
                            status="synthesizing",
                            status_message=f"Câu #{idx}/{total_segs} ({ch.name}): {msg}",
                        )

                eff_voice = ch.voice_id
                eff_pitch = ch.edge_pitch
                eff_rate = ch.edge_rate
                if active_engine == "edge_free" and not eff_voice.startswith("vi-VN-"):
                    eff_voice, eff_pitch, eff_rate = edge_fallback_map.get(
                        ch.id, ("vi-VN-HoaiMyNeural", "+0Hz", "+0%")
                    )

                cache_key = _clip_cache_key(seg, ch, active_engine, eff_voice, eff_pitch, eff_rate)
                raw_wav = clips_dir / f"seg_{seg.id:04d}_{cache_key}_raw.wav"

                if req.force_resynthesize or not raw_wav.exists() or raw_wav.stat().st_size < 100:
                    try:
                        synthesize_line(
                            text=seg.vi_text,
                            voice_id=eff_voice,
                            out_wav_path=raw_wav,
                            tts_engine=active_engine,
                            api_key=req.api_key,
                            style=seg.emotion_style,
                            gender=ch.gender,
                            edge_pitch=eff_pitch,
                            edge_rate=eff_rate,
                            allow_gtts_fallback=False,
                            allow_model_switch=False,
                            cancel_event=cancel_event,
                            on_status=report_line_status,
                        )
                    except JobCancelledError:
                        raise
                    except Exception as exc:
                        if active_engine != "edge_free" and req.auto_fallback_edge:
                            _update_state(
                                project_id,
                                status="synthesizing",
                                progress=14,
                                status_message=(
                                    f"Gemini TTS hết hạn mức ở câu #{idx}/{total_segs} → "
                                    "chuyển ĐỒNG BỘ toàn bộ video sang Edge TTS để mỗi nhân vật giữ đúng 1 giọng duy nhất!"
                                ),
                            )
                            return {}, [], True
                        seg.status = "error"
                        seg.error_message = str(exc)
                        pass_errors.append(f"Câu #{seg.id}: {exc}")
                        if len(pass_errors) >= 2:
                            break
                        continue

                files_map[seg.id] = raw_wav
                seg.status = "synthesized"
                seg.error_message = None
                pct = 12 + int((idx / max(1, total_segs)) * 56)
                eng_note = " (Edge TTS đồng bộ)" if active_engine == "edge_free" and req.tts_engine != "edge_free" else ""
                _update_state(
                    project_id,
                    status="synthesizing",
                    progress=pct,
                    status_message=f"Đã tổng hợp giọng {idx}/{total_segs} câu thoại{eng_note}...",
                    segments=segments,
                )

            return files_map, pass_errors, False

        raw_files, errors, switch_to_edge = run_synthesis_pass(req.tts_engine)
        if switch_to_edge:
            # Re-run cleanly from line 1 on Edge TTS so EVERY character has 100% consistent voice from 00:00 to end!
            raw_files, errors, _ = run_synthesis_pass("edge_free")

        if errors:
            raise RuntimeError(
                f"Có {len(errors)}/{total_segs} câu thoại tổng hợp thất bại (hệ thống không bỏ qua lời nào): "
                + "; ".join(errors[:3])
            )

        # Verify 100% completeness: every segment must have an audio file
        if len(raw_files) != total_segs:
            raise RuntimeError(f"Thiếu file âm thanh: chỉ có {len(raw_files)}/{total_segs} câu.")

        # Step 2: Precision silence trim + smart time-stretching to prevent overlaps & match video timing
        _update_state(
            project_id,
            status="mixing",
            progress=70,
            status_message="Đang căn chỉnh tốc độ & khớp thời gian từng câu thoại với khẩu hình video...",
        )

        # Optional highlight trim window for Review / Reels edits
        trim_start = max(0.0, float(req.trim_start_sec or 0.0))
        trim_end = float(req.trim_end_sec or 0.0)
        if state.duration_sec > 0:
            trim_start = min(trim_start, max(0.0, state.duration_sec - 0.5))
            if trim_end > 0:
                trim_end = min(trim_end, state.duration_sec)
        use_trim = trim_start > 0.05 or (trim_end > 0.0 and (state.duration_sec <= 0 or trim_end < state.duration_sec - 0.1))
        if use_trim:
            effective_end = trim_end if trim_end > trim_start + 0.5 else (state.duration_sec or trim_start + 60.0)
            export_duration = max(0.5, effective_end - trim_start)
            active_segments = [
                s for s in segments
                if s.end_sec > trim_start + 0.05 and s.start_sec < effective_end - 0.05
            ]
        else:
            trim_start = 0.0
            effective_end = state.duration_sec
            export_duration = state.duration_sec
            active_segments = segments

        placed_clips: list[tuple[float, float, Path]] = []
        srt_segments: list[DialogueSegment] = []
        active_total = len(active_segments)
        for idx, seg in enumerate(active_segments):
            raw_wav = raw_files[seg.id]
            fitted_wav = clips_dir / f"seg_{seg.id:04d}_fitted.wav"
            rel_start = max(0.0, seg.start_sec - trim_start)
            rel_end = min(export_duration, seg.end_sec - trim_start) if export_duration > 0 else max(rel_start + 0.4, seg.end_sec - trim_start)
            target_slot = max(0.35, rel_end - rel_start)

            if idx + 1 < active_total:
                next_rel_start = max(0.0, active_segments[idx + 1].start_sec - trim_start)
                hard_max = max(target_slot, next_rel_start - rel_start - 0.06)
            else:
                remaining_video = max(0.35, export_duration - rel_start - 0.05) if export_duration > 0 else target_slot
                hard_max = max(0.35, min(max(target_slot, remaining_video), remaining_video))

            final_dur, speed = prepare_fitted_clip(
                raw_wav=raw_wav,
                fitted_wav=fitted_wav,
                target_slot_sec=target_slot,
                hard_max_slot_sec=hard_max,
                max_speedup=req.max_speedup,
            )
            seg.audio_file = fitted_wav.name
            seg.actual_duration_sec = final_dur
            seg.speed_applied = speed
            placed_clips.append((rel_start, final_dur, fitted_wav))
            srt_seg = seg.model_copy(update={"start_sec": round(rel_start, 3), "end_sec": round(rel_start + final_dur, 3)})
            srt_segments.append(srt_seg)
            if active_total >= 40 and (idx + 1) % 20 == 0:
                fit_pct = 70 + int(((idx + 1) / active_total) * 11)
                _update_state(
                    project_id,
                    status="mixing",
                    progress=fit_pct,
                    status_message=f"Đang căn khớp tốc độ thoại {idx + 1}/{active_total} câu...",
                )

        # Write Vietnamese SRT file
        project_dir = get_project_dir(project_id)
        srt_path = project_dir / "dubbed_vi.srt"
        write_srt_file(srt_segments, state.characters, srt_path, include_speaker_name=False)

        output_mp4 = project_dir / "dubbed_output.mp4"

        def on_mix_progress(pct: int, msg: str) -> None:
            _update_state(project_id, status="mixing", progress=pct, status_message=msg, segments=segments)

        custom_bgm_file = Path(state.custom_bgm_path) if state.custom_bgm_path and Path(state.custom_bgm_path).exists() else None
        logo_file = Path(state.logo_path) if state.logo_path and Path(state.logo_path).exists() else None

        mix_timeline_and_render(
            video_path=Path(state.video_path),
            video_duration_sec=export_duration,
            placed_clips=placed_clips,
            output_video_path=output_mp4,
            work_dir=project_dir,
            audio_mix_mode=req.audio_mix_mode,
            original_volume=req.original_volume,
            dub_volume=req.dub_volume,
            srt_path=srt_path,
            burn_subtitles=req.burn_subtitles,
            trim_start_sec=trim_start if use_trim else 0.0,
            trim_duration_sec=export_duration if use_trim else 0.0,
            custom_bgm_path=custom_bgm_file,
            custom_bgm_volume=req.custom_bgm_volume,
            enable_review_frame=req.enable_review_frame,
            review_title=req.review_title,
            channel_name=req.channel_name,
            logo_path=logo_file,
            review_resolution=req.review_resolution,
            on_progress=on_mix_progress,
        )

        _update_state(
            project_id,
            status="completed",
            progress=100,
            status_message=(
                f"Hoàn tất xuất video lồng tiếng! Đủ {total_segs}/{total_segs} câu thoại "
                f"với {len(state.characters)} giọng nhân vật riêng biệt."
            ),
            error=None,
            segments=segments,
            output_video_path=str(output_mp4),
            output_srt_path=str(srt_path),
        )
    except JobCancelledError:
        _update_state(
            project_id,
            status="analyzed",
            progress=0,
            status_message="Đã hủy xuất video (các câu đã tạo giọng vẫn được lưu cache để chạy lại nhanh hơn).",
            error=None,
        )
    except Exception as exc:
        _update_state(
            project_id,
            status="error",
            progress=0,
            status_message="Quá trình lồng tiếng / xuất video gặp lỗi.",
            error=str(exc),
        )
    finally:
        with _JOB_LOCK:
            _ACTIVE_JOBS.pop(project_id, None)
            _CANCEL_EVENTS.pop(project_id, None)


# ---------------- AUTH & ADMIN ROUTES ---------------- #


@app.get("/api/auth/me")
def auth_me(request: Request) -> dict[str, Any]:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    user = get_user_by_session_token(token)
    pending_count = 0
    if user and user.get("role") == "admin":
        pending_count = sum(1 for u in list_all_users() if u["status"] == "pending")
    return {
        "authenticated": bool(user),
        "user": user,
        "pending_users_count": pending_count,
    }


@app.post("/api/auth/login")
def auth_login(req: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
    try:
        user, raw_token = authenticate_user(req.username, req.password)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc))

    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        max_age=SESSION_TTL_DAYS * 86400,
        httponly=True,
        samesite="none" if is_https else "lax",
        secure=is_https,
        path="/",
    )
    pending_count = sum(1 for u in list_all_users() if u["status"] == "pending") if user["role"] == "admin" else 0
    return {"authenticated": True, "user": user, "pending_users_count": pending_count}


@app.post("/api/auth/register")
def auth_register(req: RegisterRequest) -> dict[str, Any]:
    try:
        created = create_user(
            username=req.username,
            password=req.password,
            display_name=req.display_name,
            role="user",
            status="pending",
            max_projects=30,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {
        "registered": True,
        "user": created,
        "message": "Đăng ký thành công! Tài khoản của bạn đang ở trạng thái CHỜ DUYỆT — hãy báo Admin kích hoạt để đăng nhập.",
    }


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response) -> dict[str, bool]:
    revoke_session(request.cookies.get(SESSION_COOKIE_NAME))
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        samesite="none" if is_https else "lax",
        secure=is_https,
    )
    return {"logged_out": True}


@app.post("/api/auth/change-password")
def auth_change_password(
    req: ChangePasswordRequest,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, bool]:
    try:
        change_own_password(user["id"], req.current_password, req.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"changed": True}


@app.get("/api/admin/users")
def admin_list_users(_admin: dict[str, Any] = Depends(require_admin)) -> list[dict[str, Any]]:
    users = list_all_users()
    all_projects = list_projects()
    counts: dict[int, int] = {}
    for p in all_projects:
        oid = p.owner_id if p.owner_id is not None else _AUTH_BOOT["admin_id"]
        counts[oid] = counts.get(oid, 0) + 1
    for u in users:
        u["project_count"] = counts.get(u["id"], 0)
    return users


@app.post("/api/admin/users")
def admin_create_user(
    req: AdminCreateUserRequest,
    _admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    try:
        u = create_user(
            username=req.username,
            password=req.password,
            display_name=req.display_name,
            role=req.role,
            status=req.status,
            max_projects=req.max_projects,
        )
        u["project_count"] = 0
        return u
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.patch("/api/admin/users/{user_id}")
def admin_update_user(
    user_id: int,
    req: AdminUpdateUserRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    try:
        return update_user_admin(
            user_id=user_id,
            actor_user_id=admin["id"],
            display_name=req.display_name,
            status=req.status,
            role=req.role,
            max_projects=req.max_projects,
            new_password=req.new_password,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/admin/users/{user_id}")
def admin_delete_user(
    user_id: int,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, bool]:
    try:
        ok = delete_user_admin(user_id=user_id, actor_user_id=admin["id"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not ok:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")
    return {"deleted": True}


# ---------------- API ROUTES ---------------- #


@app.get("/api/health")
def health_check() -> dict[str, Any]:
    ffmpeg_ok = True
    ffmpeg_path = ""
    try:
        ffmpeg_path = get_ffmpeg_exe()
    except Exception:
        ffmpeg_ok = False
    return {
        "ok": True,
        "ffmpeg_ok": ffmpeg_ok,
        "ffmpeg_path": ffmpeg_path,
        "has_env_api_key": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        "voices": get_voice_catalog(),
    }


@app.get("/api/voices")
def list_voices(_user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    return get_voice_catalog()


@app.get("/api/projects")
def api_list_projects(user: dict[str, Any] = Depends(require_user)) -> list[dict[str, Any]]:
    items = list_projects()
    visible: list[ProjectState] = []
    for p in items:
        if p.owner_id is None:
            p.owner_id = _AUTH_BOOT["admin_id"]
            p.owner_username = _AUTH_BOOT["admin_username"]
            save_project(p)
        if _can_access_project(p, user):
            visible.append(p)
    return [
        {
            "id": p.id,
            "owner_username": p.owner_username or _AUTH_BOOT["admin_username"],
            "filename": p.filename,
            "duration_sec": p.duration_sec,
            "status": p.status,
            "character_count": len(p.characters),
            "segment_count": len(p.segments),
            "has_output": bool(p.output_video_path and Path(p.output_video_path).exists()),
            "updated_at": p.updated_at,
        }
        for p in visible
    ]


@app.post("/api/projects/upload")
async def upload_video(
    file: UploadFile = File(...),
    user: dict[str, Any] = Depends(require_user),
) -> ProjectState:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Không có tên file video.")

    # Enforce per-user project quota if configured (0 = unlimited)
    max_proj = int(user.get("max_projects", 0) or 0)
    if user.get("role") != "admin" and max_proj > 0:
        owned_count = sum(1 for p in list_projects() if p.owner_id == user["id"])
        if owned_count >= max_proj:
            raise HTTPException(
                status_code=403,
                detail=f"Bạn đã đạt giới hạn {max_proj} dự án. Hãy xóa bớt dự án cũ hoặc liên hệ Admin.",
            )

    safe_name = _sanitize_filename(file.filename)
    ext = Path(safe_name).suffix.lower() or ".mp4"
    if ext not in (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"):
        raise HTTPException(status_code=400, detail=f"Định dạng video chưa hỗ trợ ({ext}). Hãy dùng MP4, MOV, MKV hoặc WebM.")

    project_id = uuid.uuid4().hex[:12]
    proj_dir = get_project_dir(project_id)
    video_path = proj_dir / f"source{ext}"

    with video_path.open("wb") as out:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)

    meta = probe_video(video_path)
    state = ProjectState(
        id=project_id,
        owner_id=user["id"],
        owner_username=user["username"],
        filename=safe_name,
        video_path=str(video_path),
        duration_sec=float(meta.get("duration_sec", 0.0)),
        width=int(meta.get("width", 0)),
        height=int(meta.get("height", 0)),
        fps=float(meta.get("fps", 30.0)),
        status="uploaded",
        progress=0,
        status_message="Đã tải video lên thành công. Sẵn sàng phân tích nhân vật và lời thoại!",
    )
    save_project(state)
    return state


@app.get("/api/projects/{project_id}")
def get_project(
    project_id: str,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    state = _load_owned_project(project_id, user)
    with _JOB_LOCK:
        is_running = project_id in _ACTIVE_JOBS and _ACTIVE_JOBS[project_id].is_alive()
    if state.status in _IN_PROGRESS_STATES and not is_running:
        state.status = "analyzed" if state.segments else "uploaded"
        state.progress = 0
        state.status_message = "Tác vụ trước đã dừng (server khởi động lại). Bạn có thể bấm chạy lại."
        save_project(state)
    data = state.model_dump()
    data["duplicate_voices"] = find_duplicate_voices(state.characters)
    data["has_output"] = bool(state.output_video_path and Path(state.output_video_path).exists())
    return data


@app.put("/api/projects/{project_id}")
def update_project(
    project_id: str,
    req: ProjectUpdateRequest,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    state = _load_owned_project(project_id, user)

    cleaned_segments = sorted(req.segments, key=lambda s: (s.start_sec, s.id))
    for idx, seg in enumerate(cleaned_segments, start=1):
        seg.id = idx
        if seg.end_sec <= seg.start_sec + 0.1:
            seg.end_sec = round(seg.start_sec + 0.5, 2)

    state.characters = req.characters
    state.segments = cleaned_segments
    save_project(state)

    data = state.model_dump()
    data["duplicate_voices"] = find_duplicate_voices(state.characters)
    data["has_output"] = bool(state.output_video_path and Path(state.output_video_path).exists())
    return data


@app.delete("/api/projects/{project_id}")
def api_delete_project(
    project_id: str,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, bool]:
    _load_owned_project(project_id, user)
    ok = delete_project(project_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")
    return {"deleted": True}


@app.post("/api/projects/{project_id}/bgm")
async def upload_project_bgm(
    project_id: str,
    file: UploadFile = File(...),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    state = _load_owned_project(project_id, user)
    if not file.filename:
        raise HTTPException(status_code=400, detail="Không có tên file nhạc nền.")
    safe_name = _sanitize_filename(file.filename)
    ext = Path(safe_name).suffix.lower() or ".mp3"
    if ext not in (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"):
        raise HTTPException(status_code=400, detail="Chỉ hỗ trợ nhạc nền MP3, WAV, M4A, AAC, OGG hoặc FLAC.")
    proj_dir = get_project_dir(project_id)
    bgm_path = proj_dir / f"custom_bgm{ext}"
    with bgm_path.open("wb") as out:
        while True:
            chunk = await file.read(512 * 1024)
            if not chunk:
                break
            out.write(chunk)
    state.custom_bgm_path = str(bgm_path)
    state.custom_bgm_name = safe_name
    save_project(state)
    return {"custom_bgm_name": safe_name}


@app.delete("/api/projects/{project_id}/bgm")
def delete_project_bgm(
    project_id: str,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, bool]:
    state = _load_owned_project(project_id, user)
    if state.custom_bgm_path:
        Path(state.custom_bgm_path).unlink(missing_ok=True)
    state.custom_bgm_path = None
    state.custom_bgm_name = None
    save_project(state)
    return {"deleted": True}


@app.post("/api/projects/{project_id}/logo")
async def upload_project_logo(
    project_id: str,
    file: UploadFile = File(...),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    state = _load_owned_project(project_id, user)
    if not file.filename:
        raise HTTPException(status_code=400, detail="Không có tên file logo.")
    safe_name = _sanitize_filename(file.filename)
    ext = Path(safe_name).suffix.lower() or ".png"
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(status_code=400, detail="Chỉ hỗ trợ ảnh logo PNG, JPG hoặc WebP.")
    proj_dir = get_project_dir(project_id)
    logo_path = proj_dir / f"channel_logo{ext}"
    with logo_path.open("wb") as out:
        while True:
            chunk = await file.read(512 * 1024)
            if not chunk:
                break
            out.write(chunk)
    state.logo_path = str(logo_path)
    state.logo_name = safe_name
    save_project(state)
    return {"logo_name": safe_name}


@app.delete("/api/projects/{project_id}/logo")
def delete_project_logo(
    project_id: str,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, bool]:
    state = _load_owned_project(project_id, user)
    if state.logo_path:
        Path(state.logo_path).unlink(missing_ok=True)
    state.logo_path = None
    state.logo_name = None
    save_project(state)
    return {"deleted": True}


@app.post("/api/projects/{project_id}/analyze")
def start_analysis(
    project_id: str,
    req: AnalyzeRequest,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    state = _load_owned_project(project_id, user)

    with _JOB_LOCK:
        if project_id in _ACTIVE_JOBS and _ACTIVE_JOBS[project_id].is_alive():
            raise HTTPException(status_code=409, detail="Dự án này đang chạy một tác vụ khác. Vui lòng chờ hoặc bấm Hủy.")
        state.status = "analyzing"
        state.progress = 5
        state.error = None
        state.status_message = "Đang khởi động quy trình phân tích video đa phương thức..."
        save_project(state)
        ev = threading.Event()
        _CANCEL_EVENTS[project_id] = ev
        t = threading.Thread(target=_run_analysis_job, args=(project_id, req, ev), daemon=True)
        _ACTIVE_JOBS[project_id] = t
        t.start()

    return {"started": True, "project_id": project_id}


@app.post("/api/projects/{project_id}/cancel")
def cancel_project_job(
    project_id: str,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    state = _load_owned_project(project_id, user)
    with _JOB_LOCK:
        ev = _CANCEL_EVENTS.get(project_id)
        if ev:
            ev.set()
        _ACTIVE_JOBS.pop(project_id, None)
        _CANCEL_EVENTS.pop(project_id, None)
    fallback_status = "analyzed" if state.segments else "uploaded"
    _update_state(
        project_id,
        status=fallback_status,
        progress=0,
        status_message="Đã hủy tác vụ. Bạn có thể chọn model khác và chạy lại ngay.",
        error=None,
    )
    return {"cancelled": True, "project_id": project_id}


@app.post("/api/projects/{project_id}/auto-assign-voices")
def auto_assign_voices(
    project_id: str,
    tts_engine: str = Query(default="gemini_flash"),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    state = _load_owned_project(project_id, user)
    state.characters = assign_distinct_voices(state.characters, tts_engine=tts_engine, preserve_existing=False)
    save_project(state)
    data = state.model_dump()
    data["duplicate_voices"] = find_duplicate_voices(state.characters)
    return data


@app.post("/api/projects/{project_id}/design-voice")
def api_design_voice(
    project_id: str,
    req: DesignVoiceRequest,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    state = _load_owned_project(project_id, user)

    target = next((c for c in state.characters if c.id == req.character_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Không tìm thấy nhân vật.")

    previews_dir = get_previews_dir()
    preview_name = f"designed_{project_id}_{target.id}_{uuid.uuid4().hex[:6]}.wav"
    preview_path = previews_dir / preview_name

    try:
        voice_id, saved = design_custom_voice(
            api_key=req.api_key,
            display_name=req.display_name or target.name,
            gender=req.gender,
            prompt_description=req.prompt_description,
            tts_engine=req.tts_engine,
            preview_out_path=preview_path,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Thiết kế giọng thất bại: {exc}")

    target.voice_id = voice_id
    target.voice_source = "designed"
    target.voice_description = req.prompt_description
    save_project(state)

    return {
        "character_id": target.id,
        "voice_id": voice_id,
        "preview_url": f"/api/previews/{preview_name}" if saved else None,
    }


@app.post("/api/voices/preview")
def preview_voice(
    req: VoicePreviewRequest,
    _user: dict[str, Any] = Depends(require_user),
) -> dict[str, str]:
    previews_dir = get_previews_dir()
    key = hashlib.sha1(
        f"{req.tts_engine}|{req.gender}|{req.voice_id}|{req.edge_pitch}|{req.edge_rate}|{req.style}|{req.text}".encode("utf-8")
    ).hexdigest()[:14]
    fname = f"preview_{key}.wav"
    out_path = previews_dir / fname

    if not out_path.exists() or out_path.stat().st_size < 100:
        try:
            synthesize_line(
                text=req.text,
                voice_id=req.voice_id,
                out_wav_path=out_path,
                tts_engine=req.tts_engine,
                api_key=req.api_key,
                style=req.style,
                gender=req.gender,
                edge_pitch=req.edge_pitch,
                edge_rate=req.edge_rate,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Không thể tạo giọng thử: {exc}")

    return {"audio_url": f"/api/previews/{fname}"}


@app.post("/api/projects/{project_id}/segments/{seg_id}/preview")
def preview_segment_line(
    project_id: str,
    seg_id: int,
    req: VoicePreviewRequest,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, str]:
    state = _load_owned_project(project_id, user)
    seg = next((s for s in state.segments if s.id == seg_id), None)
    if not seg:
        raise HTTPException(status_code=404, detail="Không tìm thấy câu thoại.")
    ch = next((c for c in state.characters if c.id == seg.speaker_id), None)
    if not ch:
        raise HTTPException(status_code=404, detail="Không tìm thấy nhân vật của câu thoại này.")

    clips_dir = get_clips_dir(project_id)
    cache_key = _clip_cache_key(seg, ch, req.tts_engine)
    fname = f"seg_{seg.id:04d}_{cache_key}_raw.wav"
    out_path = clips_dir / fname

    if not out_path.exists() or out_path.stat().st_size < 100:
        try:
            synthesize_line(
                text=seg.vi_text,
                voice_id=ch.voice_id,
                out_wav_path=out_path,
                tts_engine=req.tts_engine,
                api_key=req.api_key,
                style=seg.emotion_style,
                gender=ch.gender,
                edge_pitch=ch.edge_pitch,
                edge_rate=ch.edge_rate,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Lỗi tạo giọng câu #{seg_id}: {exc}")

    return {"audio_url": f"/api/projects/{project_id}/media/clip/{fname}"}


@app.post("/api/projects/{project_id}/dub")
def start_dubbing(
    project_id: str,
    req: DubRequest,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    state = _load_owned_project(project_id, user)
    if not state.segments:
        raise HTTPException(status_code=400, detail="Chưa có kịch bản lời thoại. Hãy phân tích video trước.")

    with _JOB_LOCK:
        if project_id in _ACTIVE_JOBS and _ACTIVE_JOBS[project_id].is_alive():
            raise HTTPException(status_code=409, detail="Dự án này đang xử lý. Vui lòng đợi hoàn tất hoặc bấm Hủy.")
        state.status = "synthesizing"
        state.progress = 5
        state.error = None
        state.status_message = "Đang khởi động tổng hợp giọng nói đa nhân vật..."
        save_project(state)
        ev = threading.Event()
        _CANCEL_EVENTS[project_id] = ev
        t = threading.Thread(target=_run_dubbing_job, args=(project_id, req, ev), daemon=True)
        _ACTIVE_JOBS[project_id] = t
        t.start()

    return {"started": True, "project_id": project_id}


# ---------------- MEDIA & STATIC ROUTES ---------------- #


@app.get("/api/projects/{project_id}/media/source")
def get_source_video(
    project_id: str,
    user: dict[str, Any] = Depends(require_user),
) -> FileResponse:
    state = _load_owned_project(project_id, user)
    if not Path(state.video_path).exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy video gốc.")
    return FileResponse(state.video_path)


@app.get("/api/projects/{project_id}/media/dubbed")
def get_dubbed_video(
    project_id: str,
    download: bool = False,
    user: dict[str, Any] = Depends(require_user),
) -> FileResponse:
    state = _load_owned_project(project_id, user)
    if not state.output_video_path or not Path(state.output_video_path).exists():
        raise HTTPException(status_code=404, detail="Chưa có video lồng tiếng.")
    out_name = f"{Path(state.filename).stem}_longtieng_vi.mp4"
    if download:
        return FileResponse(state.output_video_path, media_type="video/mp4", filename=out_name)
    return FileResponse(state.output_video_path, media_type="video/mp4")


@app.get("/api/projects/{project_id}/media/srt")
def get_dubbed_srt(
    project_id: str,
    user: dict[str, Any] = Depends(require_user),
) -> FileResponse:
    state = _load_owned_project(project_id, user)
    srt_path = Path(state.output_srt_path) if state.output_srt_path else (get_project_dir(project_id) / "dubbed_vi.srt")
    if not srt_path.exists():
        write_srt_file(state.segments, state.characters, srt_path)
    out_name = f"{Path(state.filename).stem}_vi.srt"
    return FileResponse(str(srt_path), media_type="text/plain; charset=utf-8", filename=out_name)


@app.get("/api/projects/{project_id}/media/clip/{filename}")
def get_clip_audio(
    project_id: str,
    filename: str,
    user: dict[str, Any] = Depends(require_user),
) -> FileResponse:
    _load_owned_project(project_id, user)
    safe = Path(filename).name
    clip_path = get_clips_dir(project_id) / safe
    if not clip_path.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy file âm thanh.")
    return FileResponse(str(clip_path), media_type="audio/wav")


@app.get("/api/previews/{filename}")
def get_preview_audio(
    filename: str,
    _user: dict[str, Any] = Depends(require_user),
) -> FileResponse:
    safe = Path(filename).name
    p = get_previews_dir() / safe
    if not p.exists():
        raise HTTPException(status_code=404, detail="Không tìm thấy file nghe thử.")
    return FileResponse(str(p), media_type="audio/wav")


if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
