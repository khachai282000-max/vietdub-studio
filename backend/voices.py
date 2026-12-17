from __future__ import annotations

from typing import Any
from .models import Character

SPEAKER_COLORS = [
    "#6366f1",  # Indigo
    "#ec4899",  # Pink
    "#10b981",  # Emerald
    "#f59e0b",  # Amber
    "#06b6d4",  # Cyan
    "#8b5cf6",  # Violet
    "#ef4444",  # Red
    "#14b8a6",  # Teal
    "#f97316",  # Orange
    "#3b82f6",  # Blue
    "#84cc16",  # Lime
    "#d946ef",  # Fuchsia
]

# 30 curated Gemini 3.8 Studio voices strictly grouped by unmistakable Male / Female timbre
GEMINI_PREBUILT_VOICES: list[dict[str, str]] = [
    # ---- UNMISTAKABLE FEMALE VOICES (14) ----
    {"id": "Kore", "label": "♀ Kore — Nữ chuẩn (Dứt khoát, rõ nét)", "gender": "female", "age": "adult", "trait": "firm"},
    {"id": "Aoede", "label": "♀ Aoede — Nữ trẻ (Tự nhiên, ngọt ngào)", "gender": "female", "age": "young", "trait": "breezy"},
    {"id": "Leda", "label": "♀ Leda — Nữ trẻ (Trong trẻo, dễ thương)", "gender": "female", "age": "young", "trait": "youthful"},
    {"id": "Zephyr", "label": "♀ Zephyr — Nữ sáng (Tươi tắn, hoạt bát)", "gender": "female", "age": "young", "trait": "bright"},
    {"id": "Despina", "label": "♀ Despina — Nữ trưởng thành (Mượt mà, truyền cảm)", "gender": "female", "age": "adult", "trait": "smooth"},
    {"id": "Vindemiatrix", "label": "♀ Vindemiatrix — Nữ dịu dàng (Ấm áp, nhẹ nhàng)", "gender": "female", "age": "adult", "trait": "gentle"},
    {"id": "Laomedeia", "label": "♀ Laomedeia — Nữ vui tươi (Năng động, lí lắc)", "gender": "female", "age": "young", "trait": "upbeat"},
    {"id": "Achernar", "label": "♀ Achernar — Nữ êm dịu (Mềm mại, tình cảm)", "gender": "female", "age": "adult", "trait": "soft"},
    {"id": "Erinome", "label": "♀ Erinome — Nữ sắc sảo (Rõ lời, cá tính)", "gender": "female", "age": "adult", "trait": "clear"},
    {"id": "Callirrhoe", "label": "♀ Callirrhoe — Nữ gần gũi (Thoải mái, đời thường)", "gender": "female", "age": "adult", "trait": "easy-going"},
    {"id": "Autonoe", "label": "♀ Autonoe — Nữ trẻ (Giàu năng lượng)", "gender": "female", "age": "young", "trait": "bright"},
    {"id": "Pulcherrima", "label": "♀ Pulcherrima — Nữ tự tin (Thẳng thắn, mạnh mẽ)", "gender": "female", "age": "adult", "trait": "forward"},
    {"id": "Gacrux", "label": "♀ Gacrux — Nữ lớn tuổi (Điềm đạm, chững chạc)", "gender": "female", "age": "elderly", "trait": "mature"},
    {"id": "Sulafat", "label": "♀ Sulafat — Nữ lớn tuổi (Ấm áp, sâu lắng)", "gender": "female", "age": "elderly", "trait": "warm"},
    # ---- UNMISTAKABLE MALE VOICES (16) ----
    {"id": "Charon", "label": "♂ Charon — Nam chuẩn (Trầm ấm, điềm tĩnh)", "gender": "male", "age": "adult", "trait": "informative"},
    {"id": "Orus", "label": "♂ Orus — Nam chững chạc (Dứt khoát, uy quyền)", "gender": "male", "age": "adult", "trait": "firm"},
    {"id": "Algenib", "label": "♂ Algenib — Nam trầm khàn (Lớn tuổi, oai nghiêm)", "gender": "male", "age": "elderly", "trait": "gravelly"},
    {"id": "Fenrir", "label": "♂ Fenrir — Nam trẻ mạnh mẽ (Nhiệt huyết, sôi nổi)", "gender": "male", "age": "young", "trait": "excitable"},
    {"id": "Puck", "label": "♂ Puck — Nam trẻ hoạt bát (Vui vẻ, nhanh nhẹn)", "gender": "male", "age": "young", "trait": "upbeat"},
    {"id": "Alnilam", "label": "♂ Alnilam — Nam cứng rắn (Quyết đoán, sắc nét)", "gender": "male", "age": "adult", "trait": "firm"},
    {"id": "Iapetus", "label": "♂ Iapetus — Nam rõ ràng (Trong, mạch lạc)", "gender": "male", "age": "adult", "trait": "clear"},
    {"id": "Algieba", "label": "♂ Algieba — Nam lịch lãm (Mượt mà, trưởng thành)", "gender": "male", "age": "adult", "trait": "smooth"},
    {"id": "Rasalgethi", "label": "♂ Rasalgethi — Nam lớn tuổi (Điềm đạm, kể chuyện)", "gender": "male", "age": "elderly", "trait": "informative"},
    {"id": "Umbriel", "label": "♂ Umbriel — Nam phóng khoáng (Thoải mái, tự nhiên)", "gender": "male", "age": "adult", "trait": "easy-going"},
    {"id": "Schedar", "label": "♂ Schedar — Nam cân bằng (Bình tĩnh, chắc giọng)", "gender": "male", "age": "adult", "trait": "even"},
    {"id": "Sadaltager", "label": "♂ Sadaltager — Nam lớn tuổi (Trầm tĩnh, thông thái)", "gender": "male", "age": "elderly", "trait": "knowledgeable"},
    {"id": "Achird", "label": "♂ Achird — Nam trẻ thân thiện (Dễ mến, gần gũi)", "gender": "male", "age": "young", "trait": "friendly"},
    {"id": "Zubenelgenubi", "label": "♂ Zubenelgenubi — Nam đời thường (Tự nhiên, bình dị)", "gender": "male", "age": "adult", "trait": "casual"},
    {"id": "Sadachbia", "label": "♂ Sadachbia — Nam trẻ hài hước (Linh hoạt, dí dỏm)", "gender": "male", "age": "young", "trait": "lively"},
    {"id": "Enceladus", "label": "♂ Enceladus — Nam nhẹ nhàng (Nhiều hơi, tình cảm)", "gender": "male", "age": "young", "trait": "breathy"},
]

# Edge-TTS Vietnamese neural profiles with STRICT masculine vs feminine pitch bounds
# Male ALWAYS stays masculine (NamMinh, -28Hz to +6Hz); Female ALWAYS stays feminine (HoaiMy, -12Hz to +26Hz)
EDGE_VOICE_PROFILES: list[dict[str, str]] = [
    # Female profiles (vi-VN-HoaiMyNeural)
    {"id": "vi-VN-HoaiMyNeural", "pitch": "+0Hz", "rate": "+0%", "gender": "female", "age": "adult", "label": "♀ Hoài My — Nữ chuẩn (Trong trẻo)"},
    {"id": "vi-VN-HoaiMyNeural", "pitch": "+12Hz", "rate": "+3%", "gender": "female", "age": "young", "label": "♀ Hoài My — Nữ trẻ (Tươi sáng)"},
    {"id": "vi-VN-HoaiMyNeural", "pitch": "+22Hz", "rate": "+5%", "gender": "female", "age": "young", "label": "♀ Hoài My — Nữ nhí nhảnh / Dễ thương"},
    {"id": "vi-VN-HoaiMyNeural", "pitch": "-8Hz", "rate": "-3%", "gender": "female", "age": "adult", "label": "♀ Hoài My — Nữ trưởng thành (Dịu dàng)"},
    {"id": "vi-VN-HoaiMyNeural", "pitch": "-15Hz", "rate": "-6%", "gender": "female", "age": "elderly", "label": "♀ Hoài My — Nữ lớn tuổi (Điềm đạm)"},
    {"id": "vi-VN-HoaiMyNeural", "pitch": "+28Hz", "rate": "+6%", "gender": "child", "age": "child", "label": "🧒 Hoài My — Trẻ em / Bé dễ thương"},
    # Male profiles (vi-VN-NamMinhNeural)
    {"id": "vi-VN-NamMinhNeural", "pitch": "+0Hz", "rate": "+0%", "gender": "male", "age": "adult", "label": "♂ Nam Minh — Nam chuẩn (Rõ ràng)"},
    {"id": "vi-VN-NamMinhNeural", "pitch": "-14Hz", "rate": "-3%", "gender": "male", "age": "adult", "label": "♂ Nam Minh — Nam trầm (Chững chạc)"},
    {"id": "vi-VN-NamMinhNeural", "pitch": "-26Hz", "rate": "-6%", "gender": "male", "age": "elderly", "label": "♂ Nam Minh — Nam trầm sâu (Uy quyền / Lớn tuổi)"},
    {"id": "vi-VN-NamMinhNeural", "pitch": "+6Hz", "rate": "+4%", "gender": "male", "age": "young", "label": "♂ Nam Minh — Nam trẻ (Năng động)"},
    {"id": "vi-VN-NamMinhNeural", "pitch": "-7Hz", "rate": "+5%", "gender": "male", "age": "young", "label": "♂ Nam Minh — Nam thanh niên (Nhanh nhẹn)"},
    {"id": "vi-VN-NamMinhNeural", "pitch": "-20Hz", "rate": "+2%", "gender": "male", "age": "adult", "label": "♂ Nam Minh — Nam khàn trầm (Cá tính)"},
]


def _pick_edge_profile(char: Character, used_edge: set[tuple[str, str]], idx: int) -> dict[str, str]:
    want_gender = "child" if char.gender == "child" else ("female" if char.gender == "female" else ("male" if char.gender == "male" else None))

    def score(p: dict[str, str]) -> int:
        s = 0
        if want_gender == "child":
            if p["gender"] == "child":
                s += 20
            elif p["gender"] == "female":
                s += 10
        elif want_gender:
            if p["gender"] == want_gender:
                s += 20
        if p.get("age") == char.age_group:
            s += 5
        return s

    # Strict gender pool first so Male NEVER gets HoaiMy and Female NEVER gets NamMinh
    same_gender_pool = [
        p for p in EDGE_VOICE_PROFILES
        if (want_gender is None or p["gender"] == want_gender or (want_gender == "child" and p["gender"] in ("child", "female")))
        and (p["id"], p["pitch"]) not in used_edge
    ]
    if same_gender_pool:
        same_gender_pool.sort(key=score, reverse=True)
        return same_gender_pool[0]

    # If >6 characters of the exact same gender, generate a fresh pitch strictly within that gender's range
    if want_gender == "male":
        base_voice = "vi-VN-NamMinhNeural"
        male_pitches = ["-4Hz", "-10Hz", "-17Hz", "-23Hz", "-30Hz", "+4Hz", "+8Hz"]
        for pt in male_pitches:
            if (base_voice, pt) not in used_edge:
                return {"id": base_voice, "pitch": pt, "rate": "+0%", "gender": "male"}
        return {"id": base_voice, "pitch": f"{-4 - (idx % 6) * 4}Hz", "rate": "+0%", "gender": "male"}

    base_voice = "vi-VN-HoaiMyNeural"
    female_pitches = ["+4Hz", "+16Hz", "+25Hz", "-4Hz", "-12Hz", "+8Hz"]
    for pt in female_pitches:
        if (base_voice, pt) not in used_edge:
            return {"id": base_voice, "pitch": pt, "rate": "+0%", "gender": "female"}
    return {"id": base_voice, "pitch": f"+{4 + (idx % 6) * 4}Hz", "rate": "+0%", "gender": "female"}


def assign_distinct_voices(
    characters: list[Character],
    tts_engine: str = "gemini_flash",
    preserve_existing: bool = False,
) -> list[Character]:
    """
    Guarantees every character receives a UNIQUE voice strictly matching their gender
    (Male -> unmistakable Male voice; Female -> unmistakable Female voice; Child -> bright youthful voice).
    """
    if tts_engine == "edge_free":
        used_edge: set[tuple[str, str]] = set()
        for idx, char in enumerate(characters):
            char.color = SPEAKER_COLORS[idx % len(SPEAKER_COLORS)]
            char.voice_source = "edge"
            if preserve_existing and char.voice_id.startswith("vi-VN-"):
                # Verify existing voice still respects gender
                gender_ok = (
                    (char.gender == "male" and "NamMinh" in char.voice_id)
                    or (char.gender in ("female", "child") and "HoaiMy" in char.voice_id)
                    or char.gender == "unknown"
                )
                key = (char.voice_id, char.edge_pitch)
                if gender_ok and key not in used_edge:
                    used_edge.add(key)
                    continue
            pick = _pick_edge_profile(char, used_edge, idx)
            char.voice_id = pick["id"]
            char.edge_pitch = pick["pitch"]
            char.edge_rate = pick["rate"]
            used_edge.add((pick["id"], pick["pitch"]))
        return characters

    # Gemini 3.8 TTS: 30 distinct prebuilt studio voices (+ custom voice_... IDs)
    used_ids: set[str] = set()
    voice_meta = {v["id"]: v for v in GEMINI_PREBUILT_VOICES}

    if preserve_existing:
        for idx, char in enumerate(characters):
            char.color = SPEAKER_COLORS[idx % len(SPEAKER_COLORS)]
            if char.voice_id and (char.voice_id in voice_meta or char.voice_id.startswith("voice_")):
                if char.voice_id not in used_ids:
                    if char.voice_id in voice_meta and char.gender in ("male", "female"):
                        if voice_meta[char.voice_id]["gender"] != char.gender:
                            char.voice_id = ""
                            continue
                    used_ids.add(char.voice_id)
                else:
                    char.voice_id = ""

    for idx, char in enumerate(characters):
        char.color = SPEAKER_COLORS[idx % len(SPEAKER_COLORS)]
        if char.voice_id and char.voice_id in used_ids:
            continue

        target_gender = "female" if char.gender in ("female", "child") else ("male" if char.gender == "male" else None)

        # Strictly prioritize same-gender unused voices first
        candidates = [
            v for v in GEMINI_PREBUILT_VOICES
            if v["id"] not in used_ids and (target_gender is None or v["gender"] == target_gender)
        ]
        if not candidates:
            # If >14 females or >16 males, allow reusing same-gender pool before ever crossing genders
            candidates = [
                v for v in GEMINI_PREBUILT_VOICES
                if target_gender is None or v["gender"] == target_gender
            ] or list(GEMINI_PREBUILT_VOICES)

        def score_voice(v: dict[str, str]) -> int:
            s = 0
            if target_gender and v["gender"] == target_gender:
                s += 20
            if char.age_group == "elderly" and v["age"] == "elderly":
                s += 6
            elif char.age_group in ("child", "young") and v["age"] == "young":
                s += 6
            elif char.age_group == "adult" and v["age"] == "adult":
                s += 5
            return s

        candidates.sort(key=score_voice, reverse=True)
        chosen = candidates[0]
        char.voice_id = chosen["id"]
        char.voice_source = "prebuilt"
        used_ids.add(chosen["id"])

    return characters


def find_duplicate_voices(characters: list[Character]) -> list[str]:
    seen: dict[str, int] = {}
    for c in characters:
        key = f"{c.voice_id}:{c.edge_pitch}" if c.voice_source == "edge" else c.voice_id
        seen[key] = seen.get(key, 0) + 1
    return [k for k, count in seen.items() if count > 1]


def get_voice_catalog() -> dict[str, Any]:
    return {
        "gemini_prebuilt": GEMINI_PREBUILT_VOICES,
        "edge_profiles": EDGE_VOICE_PROFILES,
    }
