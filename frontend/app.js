const state = {
  user: null,
  project: null,
  voices: { gemini_prebuilt: [], edge_profiles: [] },
  hasEnvKey: false,
  pollTimer: null,
  elapsedTimer: null,
  jobStartTs: 0,
  playerMode: "source",
  autoDubAfterAnalysis: false,
  isBusy: false,
  dirty: false,
};

const $ = (id) => document.getElementById(id);

function showToast(msg, type = "info") {
  const container = $("toastContainer");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  container.appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

function showError(msg) {
  $("errorText").textContent = msg;
  $("errorBanner").classList.remove("hidden");
}

function hideError() {
  $("errorBanner").classList.add("hidden");
}

function getApiKey() {
  return $("apiKeyInput").value.trim();
}

function fmtTime(sec) {
  const s = Math.max(0, Number(sec) || 0);
  const m = Math.floor(s / 60);
  const rem = (s % 60).toFixed(1).padStart(4, "0");
  return `${String(m).padStart(2, "0")}:${rem}`;
}

function countSyllables(text) {
  const trimmed = (text || "").trim();
  if (!trimmed) return 0;
  return trimmed.split(/\s+/).length;
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, { credentials: "same-origin", ...options });
  if (res.status === 401 && !url.startsWith("/api/auth/")) {
    showLoginGate();
    throw new Error("Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.");
  }
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      detail = data.detail || JSON.stringify(data);
    } catch {
      detail = await res.text();
    }
    throw new Error(detail);
  }
  return res.json();
}

/* ---------- Auth & Admin Panel ---------- */

function showLoginGate() {
  state.user = null;
  stopPolling();
  $("authOverlay").classList.remove("hidden");
  $("mainAppContainer").classList.add("hidden");
  $("userBar").classList.add("hidden");
}

function applyAuthenticatedUser(user, pendingCount = 0) {
  state.user = user;
  $("authOverlay").classList.add("hidden");
  $("mainAppContainer").classList.remove("hidden");
  $("userBar").classList.remove("hidden");
  const roleTag = user.role === "admin" ? "👑 Admin" : "👤";
  $("userDisplayChip").textContent = `${roleTag} ${user.display_name || user.username}`;

  if (user.role === "admin") {
    $("openAdminBtn").classList.remove("hidden");
    const pb = $("pendingBadge");
    if (pendingCount > 0) {
      pb.textContent = String(pendingCount);
      pb.classList.remove("hidden");
    } else {
      pb.classList.add("hidden");
    }
  } else {
    $("openAdminBtn").classList.add("hidden");
  }

  $("defaultPwdWarning").classList.toggle("hidden", !user.is_default_admin_password);
}

async function loadAdminUsers() {
  try {
    const users = await apiFetch("/api/admin/users");
    const tbody = $("adminUsersTbody");
    tbody.innerHTML = "";
    const pendingCount = users.filter((u) => u.status === "pending").length;
    const pb = $("pendingBadge");
    if (pendingCount > 0) {
      pb.textContent = String(pendingCount);
      pb.classList.remove("hidden");
    } else {
      pb.classList.add("hidden");
    }

    for (const u of users) {
      const tr = document.createElement("tr");
      const stLabel = { active: "Hoạt động", pending: "Chờ duyệt", locked: "Đang khóa" }[u.status] || u.status;
      const stCls = `status-${u.status}`;
      const limitStr = u.max_projects === 0 ? "∞" : String(u.max_projects);
      const isSelf = state.user && u.id === state.user.id;

      tr.innerHTML = `
        <td>
          <strong>${escapeHtml(u.display_name)}</strong>
          <div style="font-size:11px;color:var(--text-muted)">@${escapeHtml(u.username)}</div>
        </td>
        <td>${u.role === "admin" ? "👑 Admin" : "Thành viên"}</td>
        <td><span class="status-pill ${stCls}">${stLabel}</span></td>
        <td>${u.project_count || 0} / ${limitStr}</td>
        <td>
          <div style="display:flex;flex-wrap:wrap;gap:5px">
            ${u.status === "pending" ? `<button type="button" class="btn btn-success btn-sm act-approve">✓ Duyệt</button>` : ""}
            ${!isSelf && u.status === "active" ? `<button type="button" class="btn btn-ghost btn-sm act-lock">🔒 Khóa</button>` : ""}
            ${!isSelf && u.status === "locked" ? `<button type="button" class="btn btn-secondary btn-sm act-unlock">🔓 Mở khóa</button>` : ""}
            <button type="button" class="btn btn-secondary btn-sm act-reset">🔑 Đặt lại MK</button>
            ${!isSelf ? `<button type="button" class="btn btn-danger-ghost btn-sm act-del">🗑</button>` : ""}
          </div>
        </td>
      `;

      tr.querySelector(".act-approve")?.addEventListener("click", async () => {
        await apiFetch(`/api/admin/users/${u.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: "active" }),
        });
        showToast(`Đã duyệt tài khoản @${u.username}!`, "success");
        await loadAdminUsers();
      });

      tr.querySelector(".act-lock")?.addEventListener("click", async () => {
        if (!confirm(`Khóa tài khoản @${u.username}? Người này sẽ bị đăng xuất ngay lập tức.`)) return;
        await apiFetch(`/api/admin/users/${u.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: "locked" }),
        });
        showToast(`Đã khóa @${u.username}.`, "info");
        await loadAdminUsers();
      });

      tr.querySelector(".act-unlock")?.addEventListener("click", async () => {
        await apiFetch(`/api/admin/users/${u.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: "active" }),
        });
        showToast(`Đã mở khóa @${u.username}.`, "success");
        await loadAdminUsers();
      });

      tr.querySelector(".act-reset")?.addEventListener("click", async () => {
        const np = prompt(`Nhập mật khẩu mới cho @${u.username} (tối thiểu 6 ký tự):`);
        if (!np) return;
        try {
          await apiFetch(`/api/admin/users/${u.id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ new_password: np }),
          });
          showToast(`Đã đặt lại mật khẩu cho @${u.username}!`, "success");
        } catch (err) {
          showError(err.message);
        }
      });

      tr.querySelector(".act-del")?.addEventListener("click", async () => {
        if (!confirm(`Xóa vĩnh viễn tài khoản @${u.username}?`)) return;
        await apiFetch(`/api/admin/users/${u.id}`, { method: "DELETE" });
        showToast(`Đã xóa tài khoản @${u.username}.`, "info");
        await loadAdminUsers();
      });

      tbody.appendChild(tr);
    }
  } catch (err) {
    showError(err.message);
  }
}

function bindAuthEvents() {
  $("tabLoginBtn").addEventListener("click", () => {
    $("tabLoginBtn").classList.add("active");
    $("tabRegisterBtn").classList.remove("active");
    $("loginForm").classList.remove("hidden");
    $("registerForm").classList.add("hidden");
    $("authErrorBox").classList.add("hidden");
    $("authSuccessBox").classList.add("hidden");
  });

  $("tabRegisterBtn").addEventListener("click", () => {
    $("tabRegisterBtn").classList.add("active");
    $("tabLoginBtn").classList.remove("active");
    $("registerForm").classList.remove("hidden");
    $("loginForm").classList.add("hidden");
    $("authErrorBox").classList.add("hidden");
    $("authSuccessBox").classList.add("hidden");
  });

  $("loginForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("authErrorBox").classList.add("hidden");
    $("loginSubmitBtn").disabled = true;
    try {
      const res = await apiFetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: $("loginUsername").value.trim(),
          password: $("loginPassword").value,
        }),
      });
      $("loginPassword").value = "";
      applyAuthenticatedUser(res.user, res.pending_users_count || 0);
      await refreshProjectList();
      showToast(`Chào mừng ${res.user.display_name}!`, "success");
    } catch (err) {
      $("authErrorText").textContent = err.message;
      $("authErrorBox").classList.remove("hidden");
    } finally {
      $("loginSubmitBtn").disabled = false;
    }
  });

  $("registerForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("authErrorBox").classList.add("hidden");
    $("authSuccessBox").classList.add("hidden");
    $("regSubmitBtn").disabled = true;
    try {
      const res = await apiFetch("/api/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: $("regUsername").value.trim(),
          display_name: $("regDisplayName").value.trim(),
          password: $("regPassword").value,
        }),
      });
      $("authSuccessBox").textContent = res.message;
      $("authSuccessBox").classList.remove("hidden");
      $("registerForm").reset();
    } catch (err) {
      $("authErrorText").textContent = err.message;
      $("authErrorBox").classList.remove("hidden");
    } finally {
      $("regSubmitBtn").disabled = false;
    }
  });

  $("logoutBtn").addEventListener("click", async () => {
    await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    state.project = null;
    $("studioWorkspace").classList.add("hidden");
    $("uploadSection").classList.remove("hidden");
    showLoginGate();
    showToast("Đã đăng xuất.", "info");
  });

  $("openAdminBtn").addEventListener("click", async () => {
    $("adminModal").classList.remove("hidden");
    await loadAdminUsers();
  });
  $("closeAdminModalBtn").addEventListener("click", () => $("adminModal").classList.add("hidden"));

  $("adminCreateUserForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiFetch("/api/admin/users", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: $("newUsername").value.trim(),
          display_name: $("newDisplayName").value.trim(),
          password: $("newPassword").value,
          role: $("newRole").value,
          status: "active",
          max_projects: Number($("newMaxProjects").value) || 0,
        }),
      });
      $("adminCreateUserForm").reset();
      $("newMaxProjects").value = "30";
      showToast("Đã tạo tài khoản mới thành công!", "success");
      await loadAdminUsers();
    } catch (err) {
      showError(err.message);
    }
  });

  const openPwd = () => $("passwordModal").classList.remove("hidden");
  $("openChangePwdBtn").addEventListener("click", openPwd);
  $("quickChangePwdBtn").addEventListener("click", openPwd);
  $("closePwdModalBtn").addEventListener("click", () => $("passwordModal").classList.add("hidden"));

  $("changePwdForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiFetch("/api/auth/change-password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          current_password: $("curPwdInput").value,
          new_password: $("newPwdInput").value,
        }),
      });
      $("changePwdForm").reset();
      $("passwordModal").classList.add("hidden");
      $("defaultPwdWarning").classList.add("hidden");
      showToast("Đã đổi mật khẩu thành công!", "success");
    } catch (err) {
      showError(err.message);
    }
  });
}

/* ---------- Init & Health ---------- */

async function initApp() {
  const savedKey = localStorage.getItem("vietdub_gemini_api_key") || "";
  $("apiKeyInput").value = savedKey;

  $("apiKeyInput").addEventListener("input", () => {
    localStorage.setItem("vietdub_gemini_api_key", $("apiKeyInput").value.trim());
  });

  $("toggleKeyBtn").addEventListener("click", () => {
    const inp = $("apiKeyInput");
    inp.type = inp.type === "password" ? "text" : "password";
  });

  $("dismissErrorBtn").addEventListener("click", hideError);

  $("cancelJobBtn").addEventListener("click", async () => {
    if (!state.project) return;
    try {
      await apiFetch(`/api/projects/${state.project.id}/cancel`, { method: "POST" });
      stopPolling();
      setBusy(false);
      hideProgress();
      showToast("Đã hủy tác vụ. Bạn có thể chọn model khác và chạy lại ngay.", "info");
    } catch (err) {
      showError(err.message);
    }
  });

  bindAuthEvents();
  bindEvents();

  try {
    const health = await apiFetch("/api/health");
    state.voices = health.voices || state.voices;
    state.hasEnvKey = Boolean(health.has_env_api_key);
    if (state.hasEnvKey) {
      $("envKeyBadge").classList.remove("hidden");
    }
    if (!health.ffmpeg_ok) {
      showError("Không tìm thấy FFmpeg trên hệ thống. Hãy kiểm tra cài đặt imageio-ffmpeg.");
    }
  } catch (err) {
    showError(`Không kết nối được backend: ${err.message}`);
  }

  try {
    const me = await apiFetch("/api/auth/me");
    if (me.authenticated && me.user) {
      applyAuthenticatedUser(me.user, me.pending_users_count || 0);
      await refreshProjectList();
    } else {
      showLoginGate();
    }
  } catch {
    showLoginGate();
  }
}

async function refreshProjectList(selectedId = null) {
  try {
    const projects = await apiFetch("/api/projects");
    const sel = $("projectSelect");
    sel.innerHTML = `<option value="">+ Dự án mới</option>`;
    for (const p of projects) {
      const opt = document.createElement("option");
      opt.value = p.id;
      const badge = p.has_output ? "✅ " : p.segment_count > 0 ? "📝 " : "🎬 ";
      opt.textContent = `${badge}${p.filename} (${p.character_count} NV, ${p.segment_count} câu)`;
      sel.appendChild(opt);
    }
    if (selectedId) {
      sel.value = selectedId;
      $("deleteProjectBtn").classList.remove("hidden");
    }
  } catch (err) {
    console.error(err);
  }
}

/* ---------- Event Bindings ---------- */

function bindEvents() {
  const dropZone = $("dropZone");
  const fileInput = $("videoFileInput");

  $("browseBtn").addEventListener("click", (e) => {
    e.stopPropagation();
    fileInput.click();
  });
  dropZone.addEventListener("click", () => fileInput.click());

  dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropZone.classList.add("dragover");
  });
  dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragover"));
  dropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropZone.classList.remove("dragover");
    const file = e.dataTransfer.files?.[0];
    if (file) handleUpload(file);
  });

  fileInput.addEventListener("change", () => {
    const file = fileInput.files?.[0];
    if (file) handleUpload(file);
    fileInput.value = "";
  });

  $("projectSelect").addEventListener("change", async () => {
    const pid = $("projectSelect").value;
    if (!pid) {
      stopPolling();
      state.project = null;
      $("studioWorkspace").classList.add("hidden");
      $("uploadSection").classList.remove("hidden");
      $("uploadedFileInfo").classList.add("hidden");
      $("analyzeBtn").disabled = true;
      $("oneClickBtn").disabled = true;
      $("deleteProjectBtn").classList.add("hidden");
      updateStepper(1);
      return;
    }
    await loadProjectById(pid);
  });

  $("deleteProjectBtn").addEventListener("click", async () => {
    if (!state.project) return;
    if (!confirm(`Xóa vĩnh viễn dự án "${state.project.filename}"?`)) return;
    try {
      await apiFetch(`/api/projects/${state.project.id}`, { method: "DELETE" });
      showToast("Đã xóa dự án.", "info");
      state.project = null;
      $("projectSelect").value = "";
      $("studioWorkspace").classList.add("hidden");
      $("uploadSection").classList.remove("hidden");
      $("deleteProjectBtn").classList.add("hidden");
      await refreshProjectList();
      updateStepper(1);
    } catch (err) {
      showError(err.message);
    }
  });

  $("analyzeBtn").addEventListener("click", () => startAnalysis(false));
  $("oneClickBtn").addEventListener("click", () => startAnalysis(true));

  $("reanalyzeBtn").addEventListener("click", () => {
    $("uploadSection").classList.remove("hidden");
    window.scrollTo({ top: 0, behavior: "smooth" });
  });

  $("saveEditsBtn").addEventListener("click", () => saveProjectEdits(true));

  $("autoAssignVoicesBtn").addEventListener("click", async () => {
    if (!state.project) return;
    await saveProjectEdits(false);
    const engine = $("dubTtsEngine").value;
    try {
      const updated = await apiFetch(
        `/api/projects/${state.project.id}/auto-assign-voices?tts_engine=${encodeURIComponent(engine)}`,
        { method: "POST" }
      );
      state.project = updated;
      renderStudio();
      showToast("Đã tự động phân bổ giọng riêng biệt cho tất cả nhân vật!", "success");
    } catch (err) {
      showError(err.message);
    }
  });

  $("dubTtsEngine").addEventListener("change", async () => {
    const engine = $("dubTtsEngine").value;
    $("ttsEngineSelect").value = engine;
    if (state.project && state.project.characters.length > 0) {
      const needsReassign = state.project.characters.some((c) =>
        engine === "edge_free" ? !c.voice_id.startsWith("vi-VN-") : c.voice_id.startsWith("vi-VN-")
      );
      if (needsReassign) {
        try {
          if (state.dirty) await saveProjectEdits(false);
          const updated = await apiFetch(
            `/api/projects/${state.project.id}/auto-assign-voices?tts_engine=${encodeURIComponent(engine)}`,
            { method: "POST" }
          );
          state.project = updated;
          renderStudio();
          showToast("Đã tự động chuyển đổi giọng tương ứng với động cơ TTS mới.", "info");
          return;
        } catch (err) {
          showError(err.message);
        }
      }
      renderCharacters();
    }
  });

  $("ttsEngineSelect").addEventListener("change", () => {
    $("dubTtsEngine").value = $("ttsEngineSelect").value;
  });

  $("addCharBtn").addEventListener("click", () => {
    if (!state.project) return;
    const idx = state.project.characters.length + 1;
    const colors = ["#6366f1", "#ec4899", "#10b981", "#f59e0b", "#06b6d4", "#8b5cf6", "#ef4444"];
    const usedVoices = new Set(state.project.characters.map((c) => c.voice_id));
    const freeVoice = (state.voices.gemini_prebuilt || []).find((v) => !usedVoices.has(v.id)) || { id: "Kore" };
    state.project.characters.push({
      id: `CHAR_${Date.now().toString().slice(-4)}`,
      name: `Nhân vật ${idx}`,
      gender: "unknown",
      age_group: "adult",
      appearance: "Thêm thủ công",
      personality: "",
      voice_description: "Natural clear Vietnamese speaker",
      voice_id: $("dubTtsEngine").value === "edge_free" ? "vi-VN-HoaiMyNeural" : freeVoice.id,
      voice_source: $("dubTtsEngine").value === "edge_free" ? "edge" : "prebuilt",
      color: colors[(idx - 1) % colors.length],
      edge_pitch: `${((idx % 7) - 3) * 10}Hz`.replace(/^(\d)/, "+$1"),
      edge_rate: "+0%",
    });
    state.dirty = true;
    renderStudio();
  });

  $("addSegmentBtn").addEventListener("click", () => {
    if (!state.project) return;
    const vid = $("studioVideo");
    const cur = Number((vid.currentTime || 0).toFixed(2));
    const firstChar = state.project.characters[0]?.id || "CHAR_1";
    const newId = state.project.segments.length + 1;
    state.project.segments.push({
      id: newId,
      speaker_id: firstChar,
      start_sec: cur,
      end_sec: Number(Math.min(state.project.duration_sec || cur + 2, cur + 2.0).toFixed(2)),
      zh_text: "",
      vi_text: "Nhập lời thoại tiếng Việt...",
      emotion_style: "natural conversational",
      status: "pending",
    });
    state.project.segments.sort((a, b) => a.start_sec - b.start_sec);
    state.dirty = true;
    renderStudio();
  });

  $("origVolSlider").addEventListener("input", () => {
    $("origVolLabel").textContent = `${$("origVolSlider").value}%`;
  });

  $("maxSpeedSlider").addEventListener("input", () => {
    $("maxSpeedLabel").textContent = `${(Number($("maxSpeedSlider").value) / 100).toFixed(2)}x`;
  });

  $("bgmVolSlider").addEventListener("input", () => {
    $("bgmVolLabel").textContent = `${$("bgmVolSlider").value}%`;
  });

  $("enableReviewFrameCheck").addEventListener("change", () => {
    $("reviewFrameFields").classList.toggle("hidden", !$("enableReviewFrameCheck").checked);
  });

  $("uploadBgmBtn").addEventListener("click", () => $("bgmFileInput").click());
  $("bgmFileInput").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file || !state.project) return;
    const fd = new FormData();
    fd.append("file", file);
    $("uploadBgmBtn").disabled = true;
    try {
      const res = await apiFetch(`/api/projects/${state.project.id}/bgm`, { method: "POST", body: fd });
      state.project.custom_bgm_name = res.custom_bgm_name;
      renderPostProdAssets();
      showToast(`Đã tải nhạc nền: ${res.custom_bgm_name}`, "success");
    } catch (err) {
      showError(err.message);
    } finally {
      $("uploadBgmBtn").disabled = false;
      e.target.value = "";
    }
  });

  $("clearBgmBtn").addEventListener("click", async () => {
    if (!state.project) return;
    try {
      await apiFetch(`/api/projects/${state.project.id}/bgm`, { method: "DELETE" });
      state.project.custom_bgm_name = null;
      renderPostProdAssets();
      showToast("Đã gỡ nhạc nền riêng.", "info");
    } catch (err) {
      showError(err.message);
    }
  });

  $("uploadLogoBtn").addEventListener("click", () => $("logoFileInput").click());
  $("logoFileInput").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file || !state.project) return;
    const fd = new FormData();
    fd.append("file", file);
    $("uploadLogoBtn").disabled = true;
    try {
      const res = await apiFetch(`/api/projects/${state.project.id}/logo`, { method: "POST", body: fd });
      state.project.logo_name = res.logo_name;
      renderPostProdAssets();
      showToast(`Đã tải logo kênh: ${res.logo_name}`, "success");
    } catch (err) {
      showError(err.message);
    } finally {
      $("uploadLogoBtn").disabled = false;
      e.target.value = "";
    }
  });

  $("clearLogoBtn").addEventListener("click", async () => {
    if (!state.project) return;
    try {
      await apiFetch(`/api/projects/${state.project.id}/logo`, { method: "DELETE" });
      state.project.logo_name = null;
      renderPostProdAssets();
      showToast("Đã gỡ logo kênh.", "info");
    } catch (err) {
      showError(err.message);
    }
  });

  $("modeSourceBtn").addEventListener("click", () => switchVideoMode("source"));
  $("modeDubbedBtn").addEventListener("click", () => switchVideoMode("dubbed"));

  $("renderDubBtn").addEventListener("click", startDubbing);

  // Sync video timeupdate -> active subtitle + timeline playhead + highlight segment card
  const video = $("studioVideo");
  video.addEventListener("timeupdate", () => {
    if (!state.project) return;
    const t = video.currentTime || 0;
    $("currentTimeDisplay").textContent = fmtTime(t);
    const dur = state.project.duration_sec || video.duration || 1;
    $("timelinePlayhead").style.left = `${Math.min(100, (t / dur) * 100)}%`;

    const active = state.project.segments.find((s) => t >= s.start_sec && t <= s.end_sec);
    const overlay = $("liveSubOverlay");
    if (active) {
      const ch = state.project.characters.find((c) => c.id === active.speaker_id);
      overlay.style.borderLeftColor = ch?.color || "#6366f1";
      overlay.innerHTML = `<span style="color:${ch?.color || "#a5b4fc"};font-weight:700">${escapeHtml(ch?.name || active.speaker_id)}:</span> ${escapeHtml(active.vi_text)}`;
      overlay.classList.remove("hidden");
    } else {
      overlay.classList.add("hidden");
    }

    document.querySelectorAll(".seg-card.active-playing").forEach((el) => el.classList.remove("active-playing"));
    if (active) {
      const card = document.querySelector(`.seg-card[data-seg-id="${active.id}"]`);
      if (card) card.classList.add("active-playing");
    }
  });

  $("timelineBar").addEventListener("click", (e) => {
    if (!state.project) return;
    const rect = $("timelineBar").getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const dur = state.project.duration_sec || $("studioVideo").duration || 0;
    $("studioVideo").currentTime = ratio * dur;
  });
}

/* ---------- Upload & Load ---------- */

async function handleUpload(file) {
  hideError();
  setProgress(15, `Đang tải lên "${file.name}"...`, true);
  const formData = new FormData();
  formData.append("file", file);

  try {
    const proj = await apiFetch("/api/projects/upload", {
      method: "POST",
      body: formData,
    });
    hideProgress();
    state.project = proj;
    const isLong = (proj.duration_sec || 0) > 300;
    const chunkCount = isLong ? Math.ceil(proj.duration_sec / 270) : 1;
    $("uploadedFileInfo").textContent = isLong
      ? `✅ Video dài: ${proj.filename} (${fmtTime(proj.duration_sec)} • ${proj.width}x${proj.height}) — Tự động chia ${chunkCount} khúc (4.5 phút/khúc), đồng bộ nhân vật xuyên suốt & tự lưu tiến độ từng khúc!`
      : `✅ Đã tải: ${proj.filename} (${fmtTime(proj.duration_sec)} • ${proj.width}x${proj.height})`;
    $("uploadedFileInfo").classList.remove("hidden");
    $("analyzeBtn").disabled = false;
    $("oneClickBtn").disabled = false;
    $("deleteProjectBtn").classList.remove("hidden");
    await refreshProjectList(proj.id);
    showToast("Tải video thành công! Bấm Phân tích để bắt đầu.", "success");
  } catch (err) {
    hideProgress();
    showError(`Lỗi tải video: ${err.message}`);
  }
}

async function loadProjectById(projectId) {
  hideError();
  try {
    const proj = await apiFetch(`/api/projects/${projectId}`);
    state.project = proj;
    state.dirty = false;
    $("deleteProjectBtn").classList.remove("hidden");
    $("uploadedFileInfo").textContent = `✅ Dự án: ${proj.filename} (${fmtTime(proj.duration_sec)} • ${proj.width}x${proj.height})`;
    $("uploadedFileInfo").classList.remove("hidden");
    $("analyzeBtn").disabled = false;
    $("oneClickBtn").disabled = false;

    if (["analyzing", "verifying", "designing_voices", "synthesizing", "mixing"].includes(proj.status)) {
      setBusy(true);
      setProgress(proj.progress, proj.status_message, true);
      startPolling(proj.id);
    } else {
      setBusy(false);
      hideProgress();
      if (proj.status === "error" && proj.error) {
        showError(proj.error);
      }
    }

    if (proj.characters.length > 0 || proj.segments.length > 0) {
      $("uploadSection").classList.add("hidden");
      $("studioWorkspace").classList.remove("hidden");
      renderStudio();
      loadVideoSource(proj.has_output ? "dubbed" : "source");
      updateStepper(proj.has_output ? 3 : 2);
    } else {
      $("uploadSection").classList.remove("hidden");
      $("studioWorkspace").classList.add("hidden");
      updateStepper(1);
    }
  } catch (err) {
    showError(err.message);
  }
}

/* ---------- Analysis & Dubbing Jobs ---------- */

async function startAnalysis(autoDub = false) {
  if (!state.project || state.isBusy) return;
  hideError();
  const apiKey = getApiKey();
  if (!apiKey && !state.hasEnvKey) {
    showError("Vui lòng nhập Gemini API Key ở thanh trên cùng trước khi phân tích video.");
    $("apiKeyInput").focus();
    return;
  }

  state.autoDubAfterAnalysis = autoDub;
  const ttsEngine = $("ttsEngineSelect").value;
  $("dubTtsEngine").value = ttsEngine;
  setBusy(true);

  try {
    await apiFetch(`/api/projects/${state.project.id}/analyze`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        api_key: apiKey || null,
        analysis_model: $("analysisModel").value,
        enable_verification_pass: $("enableVerifyCheck").checked,
        translation_style: $("translationStyle").value,
        tts_engine: ttsEngine,
        auto_design_voices: $("autoDesignVoicesCheck").checked,
      }),
    });
    setProgress(5, "Đang tối ưu & gửi video tới Gemini để nhận diện nhân vật và dịch thoại...", true);
    startPolling(state.project.id);
  } catch (err) {
    setBusy(false);
    showError(err.message);
  }
}

async function startDubbing() {
  if (!state.project || state.isBusy) return;
  hideError();

  const ttsEngine = $("dubTtsEngine").value;
  const apiKey = getApiKey();
  if (ttsEngine !== "edge_free" && !apiKey && !state.hasEnvKey) {
    showError("Vui lòng nhập Gemini API Key (hoặc chọn Edge TTS Miễn Phí) để tổng hợp giọng nói.");
    $("apiKeyInput").focus();
    return;
  }

  if (state.dirty) {
    await saveProjectEdits(false);
  }

  setBusy(true);
  try {
    await apiFetch(`/api/projects/${state.project.id}/dub`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        api_key: apiKey || null,
        tts_engine: ttsEngine,
        audio_mix_mode: $("audioMixMode").value,
        original_volume: Number($("origVolSlider").value) / 100,
        dub_volume: 1.05,
        max_speedup: Number($("maxSpeedSlider").value) / 100,
        burn_subtitles: $("burnSubCheck").checked,
        auto_design_voices: $("dubAutoDesignCheck").checked,
        auto_fallback_edge: $("autoFallbackEdgeCheck").checked,
        trim_start_sec: Math.max(0, Number($("trimStartInput").value) || 0),
        trim_end_sec: Math.max(0, Number($("trimEndInput").value) || 0),
        custom_bgm_volume: Number($("bgmVolSlider").value) / 100,
        enable_review_frame: $("enableReviewFrameCheck").checked,
        review_title: $("reviewTitleInput").value.trim(),
        channel_name: $("channelNameInput").value.trim(),
        review_resolution: $("reviewResSelect").value || "540p",
      }),
    });
    setProgress(8, "Đang khởi động tổng hợp giọng nói đa nhân vật...", true);
    startPolling(state.project.id);
  } catch (err) {
    setBusy(false);
    showError(err.message);
  }
}

function setBusy(busy) {
  state.isBusy = busy;
  const hasProj = Boolean(state.project);
  $("analyzeBtn").disabled = busy || !hasProj;
  $("oneClickBtn").disabled = busy || !hasProj;
  $("renderDubBtn").disabled = busy || !hasProj;
  $("reanalyzeBtn").disabled = busy;
  $("analyzeBtn").textContent = busy
    ? "⏳ Đang xử lý..."
    : "🔍 Phân tích nhân vật & lời thoại";
  $("renderDubBtn").textContent = busy
    ? "⏳ Đang lồng tiếng & xuất video..."
    : "🎙️ Tổng hợp giọng & Xuất Video Lồng Tiếng (MP4)";
}

function startPolling(projectId) {
  stopPolling();
  state.pollTimer = setInterval(async () => {
    try {
      const proj = await apiFetch(`/api/projects/${projectId}`);
      state.project = proj;

      if (["analyzing", "verifying", "designing_voices", "synthesizing", "mixing"].includes(proj.status)) {
        setBusy(true);
        setProgress(proj.progress, proj.status_message, true);
        return;
      }

      stopPolling();
      setBusy(false);
      hideProgress();
      await refreshProjectList(proj.id);

      if (proj.status === "error") {
        showError(proj.error || proj.status_message);
        if (proj.segments.length > 0) {
          renderStudio();
        }
        return;
      }

      if (proj.status === "analyzed") {
        $("uploadSection").classList.add("hidden");
        $("studioWorkspace").classList.remove("hidden");
        renderStudio();
        loadVideoSource("source");
        updateStepper(2);
        showToast(proj.status_message, "success");

        if (state.autoDubAfterAnalysis) {
          state.autoDubAfterAnalysis = false;
          startDubbing();
        }
        return;
      }

      if (proj.status === "completed") {
        $("uploadSection").classList.add("hidden");
        $("studioWorkspace").classList.remove("hidden");
        renderStudio();
        loadVideoSource("dubbed");
        updateStepper(3);
        showToast(proj.status_message, "success");
      }
    } catch (err) {
      stopPolling();
      setBusy(false);
      hideProgress();
      showError(`Mất kết nối khi theo dõi tiến trình: ${err.message}`);
    }
  }, 1300);
}

function stopPolling() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

/* ---------- Save Edits ---------- */

async function saveProjectEdits(notify = true) {
  if (!state.project) return;
  try {
    const updated = await apiFetch(`/api/projects/${state.project.id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        characters: state.project.characters,
        segments: state.project.segments,
      }),
    });
    state.project = updated;
    state.dirty = false;
    renderStudio();
    if (notify) showToast("Đã lưu toàn bộ chỉnh sửa nhân vật & lời thoại!", "success");
  } catch (err) {
    showError(`Không lưu được chỉnh sửa: ${err.message}`);
  }
}

/* ---------- Rendering Studio UI ---------- */

function updateStepper(activeStep) {
  document.querySelectorAll(".step").forEach((el) => {
    const n = Number(el.dataset.step);
    el.classList.remove("active", "done");
    if (n < activeStep) el.classList.add("done");
    else if (n === activeStep) el.classList.add("active");
  });
}

function setProgress(pct, message, showSpinner = true) {
  $("progressBanner").classList.remove("hidden");
  $("progressPercent").textContent = `${Math.round(pct)}%`;
  $("progressFill").style.width = `${Math.max(2, Math.min(100, pct))}%`;
  $("progressMessage").textContent = message;
  $("progressSpinner").classList.toggle("hidden", !showSpinner);
  if (showSpinner && !state.elapsedTimer) {
    state.jobStartTs = Date.now();
    $("progressElapsed").textContent = "00:00";
    state.elapsedTimer = setInterval(() => {
      const sec = Math.floor((Date.now() - state.jobStartTs) / 1000);
      const m = String(Math.floor(sec / 60)).padStart(2, "0");
      const s = String(sec % 60).padStart(2, "0");
      $("progressElapsed").textContent = `${m}:${s}`;
    }, 1000);
  }
}

function hideProgress() {
  $("progressBanner").classList.add("hidden");
  if (state.elapsedTimer) {
    clearInterval(state.elapsedTimer);
    state.elapsedTimer = null;
  }
}

function loadVideoSource(mode) {
  if (!state.project) return;
  const video = $("studioVideo");
  const curTime = video.currentTime || 0;
  const wasPlaying = !video.paused;

  state.playerMode = mode;
  $("modeSourceBtn").classList.toggle("active", mode === "source");
  $("modeDubbedBtn").classList.toggle("active", mode === "dubbed");
  $("modeDubbedBtn").disabled = !state.project.has_output;

  const bust = Date.now();
  const src =
    mode === "dubbed" && state.project.has_output
      ? `/api/projects/${state.project.id}/media/dubbed?t=${bust}`
      : `/api/projects/${state.project.id}/media/source`;

  if (video.dataset.currentSrc !== src) {
    video.dataset.currentSrc = src;
    video.src = src;
    video.addEventListener(
      "loadedmetadata",
      () => {
        if (curTime > 0 && curTime < video.duration) {
          video.currentTime = curTime;
        }
        if (wasPlaying) video.play().catch(() => {});
      },
      { once: true }
    );
  }
}

function switchVideoMode(mode) {
  if (mode === "dubbed" && !state.project?.has_output) return;
  loadVideoSource(mode);
}

function renderStudio() {
  const p = state.project;
  if (!p) return;

  $("statFilename").textContent = p.filename;
  $("statDuration").textContent = fmtTime(p.duration_sec);
  $("statCharCount").textContent = `${p.characters.length} nhân vật`;
  $("statSegCount").textContent = `${p.segments.length} câu thoại`;

  const dupVoices = computeDuplicateVoices(p.characters);
  const uniqueStat = $("uniqueVoiceStat");
  if (dupVoices.length === 0) {
    $("statVoiceUnique").textContent = "✓ 100% khác nhau";
    uniqueStat.className = "stat-pill stat-green";
    $("duplicateVoiceWarning").classList.add("hidden");
  } else {
    $("statVoiceUnique").textContent = `⚠ Trùng ${dupVoices.length} giọng`;
    uniqueStat.className = "stat-pill stat-warn";
    $("duplicateVoiceWarning").classList.remove("hidden");
  }

  // Audit note
  const noteParts = [];
  if (p.analysis_summary) noteParts.push(`<strong>Tóm tắt:</strong> ${escapeHtml(p.analysis_summary)}`);
  if (p.audit_report) noteParts.push(`<strong>Kiểm định Vòng 2:</strong> ${escapeHtml(p.audit_report)}`);
  if (noteParts.length > 0) {
    $("auditNoteBox").innerHTML = noteParts.join(" &nbsp;|&nbsp; ");
    $("auditNoteBox").classList.remove("hidden");
  } else {
    $("auditNoteBox").classList.add("hidden");
  }

  // Download bar
  if (p.has_output) {
    $("downloadBar").classList.remove("hidden");
    $("downloadMp4Link").href = `/api/projects/${p.id}/media/dubbed?download=true`;
    $("downloadSrtLink").href = `/api/projects/${p.id}/media/srt`;
    $("modeDubbedBtn").disabled = false;
  } else {
    $("downloadBar").classList.add("hidden");
    $("modeDubbedBtn").disabled = true;
  }

  renderPostProdAssets();
  renderTimeline();
  renderCharacters();
  renderSegments();
}

function renderPostProdAssets() {
  const p = state.project;
  if (!p) return;
  if (p.custom_bgm_name) {
    $("bgmStatusText").textContent = `✅ ${p.custom_bgm_name}`;
    $("clearBgmBtn").classList.remove("hidden");
  } else {
    $("bgmStatusText").textContent = "Chưa chọn nhạc nền riêng";
    $("clearBgmBtn").classList.add("hidden");
  }
  if (p.logo_name) {
    $("logoStatusText").textContent = `✅ ${p.logo_name}`;
    $("clearLogoBtn").classList.remove("hidden");
  } else {
    $("logoStatusText").textContent = "Chưa có logo";
    $("clearLogoBtn").classList.add("hidden");
  }
}

function computeDuplicateVoices(characters) {
  const counts = {};
  for (const c of characters) {
    const key = c.voice_source === "edge" ? `${c.voice_id}:${c.edge_pitch}` : c.voice_id;
    counts[key] = (counts[key] || 0) + 1;
  }
  return Object.keys(counts).filter((k) => counts[k] > 1);
}

function renderTimeline() {
  const p = state.project;
  const bar = $("timelineBar");
  bar.querySelectorAll(".timeline-block").forEach((b) => b.remove());
  const dur = Math.max(1, p.duration_sec || 1);
  const charColor = Object.fromEntries(p.characters.map((c) => [c.id, c.color]));

  for (const seg of p.segments) {
    const block = document.createElement("div");
    block.className = "timeline-block";
    const leftPct = (seg.start_sec / dur) * 100;
    const widthPct = Math.max(0.5, ((seg.end_sec - seg.start_sec) / dur) * 100);
    block.style.left = `${leftPct}%`;
    block.style.width = `${widthPct}%`;
    block.style.background = charColor[seg.speaker_id] || "#6366f1";
    block.title = `#${seg.id} (${fmtTime(seg.start_sec)} - ${fmtTime(seg.end_sec)}): ${seg.vi_text}`;
    block.addEventListener("click", (e) => {
      e.stopPropagation();
      const vid = $("studioVideo");
      vid.currentTime = seg.start_sec;
      vid.play().catch(() => {});
    });
    bar.appendChild(block);
  }
}

function pickBestVoiceForGender(ch, engine, allCharacters) {
  const used = new Set(
    allCharacters
      .filter((c) => c.id !== ch.id)
      .map((c) => (engine === "edge_free" ? `${c.voice_id}|${c.edge_pitch}` : c.voice_id))
  );
  const want = ch.gender === "child" ? "child" : ch.gender === "female" ? "female" : "male";

  if (engine === "edge_free") {
    const profiles = state.voices.edge_profiles || [];
    const pool = profiles.filter((vp) =>
      want === "child" ? vp.gender === "child" || vp.gender === "female" : vp.gender === want
    );
    const chosen = pool.find((vp) => !used.has(`${vp.id}|${vp.pitch}`)) || pool[0] || profiles[0];
    if (chosen) {
      ch.voice_id = chosen.id;
      ch.edge_pitch = chosen.pitch;
      ch.edge_rate = chosen.rate;
      ch.voice_source = "edge";
    }
    return;
  }

  const prebuilt = state.voices.gemini_prebuilt || [];
  const targetG = want === "male" ? "male" : "female";
  const pool = prebuilt.filter((v) => v.gender === targetG);
  const chosen = pool.find((v) => !used.has(v.id)) || pool[0] || prebuilt[0];
  if (chosen) {
    ch.voice_id = chosen.id;
    ch.voice_source = "prebuilt";
  }
}

function renderCharacters() {
  const p = state.project;
  const list = $("charactersList");
  list.innerHTML = "";
  const engine = $("dubTtsEngine").value;

  const lineCounts = {};
  for (const seg of p.segments) {
    lineCounts[seg.speaker_id] = (lineCounts[seg.speaker_id] || 0) + 1;
  }

  const frag = document.createDocumentFragment();
  for (const ch of p.characters) {
    const card = document.createElement("div");
    card.className = "char-card";
    card.style.borderLeftColor = ch.color || "#6366f1";

    // Build clearly grouped Male / Female voice dropdown options
    let voiceOptionsHtml = "";
    if (engine === "edge_free") {
      const profiles = state.voices.edge_profiles || [];
      const curVal = `${ch.voice_id}|${ch.edge_pitch || "+0Hz"}|${ch.edge_rate || "+0%"}`;
      const maleOpts = profiles
        .filter((vp) => vp.gender === "male")
        .map((vp) => {
          const val = `${vp.id}|${vp.pitch}|${vp.rate}`;
          return `<option value="${escapeAttr(val)}" ${val === curVal ? "selected" : ""}>${escapeHtml(vp.label)} (${vp.pitch})</option>`;
        })
        .join("");
      const femaleOpts = profiles
        .filter((vp) => vp.gender !== "male")
        .map((vp) => {
          const val = `${vp.id}|${vp.pitch}|${vp.rate}`;
          return `<option value="${escapeAttr(val)}" ${val === curVal ? "selected" : ""}>${escapeHtml(vp.label)} (${vp.pitch})</option>`;
        })
        .join("");
      voiceOptionsHtml = `
        <optgroup label="♂ GIỌNG NAM (Nam Minh — Trầm rõ ràng)">${maleOpts}</optgroup>
        <optgroup label="♀ GIỌNG NỮ &amp; TRẺ EM (Hoài My — Trong trẻo)">${femaleOpts}</optgroup>
      `;
    } else {
      const prebuilt = state.voices.gemini_prebuilt || [];
      if (ch.voice_source === "designed" && ch.voice_id.startsWith("voice_")) {
        voiceOptionsHtml += `<option value="${escapeAttr(ch.voice_id)}" selected>✨ Giọng AI thiết kế riêng (${ch.voice_id.slice(0, 14)}...)</option>`;
      }
      const maleOpts = prebuilt
        .filter((v) => v.gender === "male")
        .map((v) => `<option value="${escapeAttr(v.id)}" ${v.id === ch.voice_id ? "selected" : ""}>${escapeHtml(v.label)}</option>`)
        .join("");
      const femaleOpts = prebuilt
        .filter((v) => v.gender === "female")
        .map((v) => `<option value="${escapeAttr(v.id)}" ${v.id === ch.voice_id ? "selected" : ""}>${escapeHtml(v.label)}</option>`)
        .join("");
      voiceOptionsHtml += `
        <optgroup label="♂ GIỌNG NAM STUDIO (${prebuilt.filter((v) => v.gender === "male").length} giọng)">${maleOpts}</optgroup>
        <optgroup label="♀ GIỌNG NỮ STUDIO (${prebuilt.filter((v) => v.gender === "female").length} giọng)">${femaleOpts}</optgroup>
      `;
    }

    const lines = lineCounts[ch.id] || 0;
    const genderClass = ch.gender === "female" ? "gender-female" : ch.gender === "child" ? "gender-child" : "gender-male";

    card.innerHTML = `
      <div class="char-top">
        <div class="char-name-group">
          <span class="char-dot" style="background:${ch.color || "#6366f1"}"></span>
          <input type="text" class="char-name-input" value="${escapeAttr(ch.name)}" />
          <select class="char-gender-select ${genderClass}" title="Chọn giới tính giọng nói (tự động đổi sang giọng Nam/Nữ rõ ràng)">
            <option value="male" ${ch.gender === "male" ? "selected" : ""}>♂ Nam</option>
            <option value="female" ${ch.gender === "female" ? "selected" : ""}>♀ Nữ</option>
            <option value="child" ${ch.gender === "child" ? "selected" : ""}>🧒 Trẻ em</option>
            <option value="unknown" ${ch.gender === "unknown" ? "selected" : ""}>⚪ Khác</option>
          </select>
          <span class="badge" style="background:rgba(255,255,255,0.08)">${lines} câu</span>
        </div>
        <button type="button" class="icon-btn del-char-btn" title="Xóa nhân vật">🗑</button>
      </div>
      <div class="char-meta">${escapeHtml(ch.appearance || ch.voice_description || "Không có mô tả")}</div>
      <div class="char-controls">
        <select class="char-voice-select">${voiceOptionsHtml}</select>
        <button type="button" class="btn btn-secondary btn-sm preview-voice-btn" title="Nghe thử giọng nhân vật">🔊 Thử</button>
        ${
          engine !== "edge_free"
            ? `<button type="button" class="btn btn-ghost btn-sm design-voice-btn" title="Dùng Gemini Voice Design tạo giọng AI độc quyền cho nhân vật này">✨ Tạo giọng riêng</button>`
            : ""
        }
      </div>
    `;

    card.querySelector(".char-name-input").addEventListener("input", (e) => {
      ch.name = e.target.value;
      state.dirty = true;
      renderSegments();
    });

    card.querySelector(".char-gender-select").addEventListener("change", (e) => {
      ch.gender = e.target.value;
      pickBestVoiceForGender(ch, engine, p.characters);
      state.dirty = true;
      renderStudio();
      const gName = { male: "♂ Giọng Nam", female: "♀ Giọng Nữ", child: "🧒 Giọng Trẻ em", unknown: "Khác" }[ch.gender];
      showToast(`Đã chuyển "${ch.name}" sang ${gName} (${ch.voice_id})`, "success");
    });

    card.querySelector(".char-voice-select").addEventListener("change", (e) => {
      if (engine === "edge_free") {
        const [vid, pitch, rate] = e.target.value.split("|");
        ch.voice_id = vid;
        ch.edge_pitch = pitch;
        ch.edge_rate = rate;
        ch.voice_source = "edge";
        ch.gender = vid.includes("NamMinh") ? "male" : (pitch === "+28Hz" ? "child" : "female");
      } else {
        ch.voice_id = e.target.value;
        ch.voice_source = ch.voice_id.startsWith("voice_") ? "designed" : "prebuilt";
        const meta = (state.voices.gemini_prebuilt || []).find((v) => v.id === ch.voice_id);
        if (meta && meta.gender) ch.gender = meta.gender;
      }
      state.dirty = true;
      renderStudio();
    });

    card.querySelector(".preview-voice-btn").addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      btn.textContent = "⏳";
      try {
        const sampleLine =
          p.segments.find((s) => s.speaker_id === ch.id)?.vi_text ||
          `Xin chào, tôi là ${ch.name}. Đây là giọng lồng tiếng thử nghiệm của tôi.`;
        const res = await apiFetch("/api/voices/preview", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            api_key: getApiKey() || null,
            voice_id: ch.voice_id,
            tts_engine: engine,
            text: sampleLine,
            style: "natural and expressive Vietnamese dubbing",
            gender: ch.gender || "unknown",
            edge_pitch: ch.edge_pitch || "+0Hz",
            edge_rate: ch.edge_rate || "+0%",
          }),
        });
        playAudioUrl(res.audio_url);
      } catch (err) {
        showError(err.message);
      } finally {
        btn.disabled = false;
        btn.textContent = "🔊 Thử";
      }
    });

    const designBtn = card.querySelector(".design-voice-btn");
    if (designBtn) {
      designBtn.addEventListener("click", async () => {
        const desc = prompt(
          `Mô tả chất giọng tiếng Anh cho nhân vật "${ch.name}" (Gemini Voice Design sẽ tạo giọng tiếng Việt độc quyền):`,
          ch.voice_description || `Expressive ${ch.age_group} ${ch.gender} Vietnamese voice actor`
        );
        if (!desc) return;
        designBtn.disabled = true;
        designBtn.textContent = "⏳ Đang tạo...";
        try {
          const res = await apiFetch(`/api/projects/${p.id}/design-voice`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              api_key: getApiKey() || null,
              character_id: ch.id,
              display_name: ch.name,
              gender: ch.gender === "male" || ch.gender === "female" ? ch.gender : "neutral",
              prompt_description: desc,
              tts_engine: engine,
            }),
          });
          ch.voice_id = res.voice_id;
          ch.voice_source = "designed";
          ch.voice_description = desc;
          renderStudio();
          showToast(`Đã thiết kế giọng AI độc quyền cho "${ch.name}"!`, "success");
          if (res.preview_url) playAudioUrl(res.preview_url);
        } catch (err) {
          showError(err.message);
        } finally {
          designBtn.disabled = false;
          designBtn.textContent = "✨ Tạo giọng riêng";
        }
      });
    }

    card.querySelector(".del-char-btn").addEventListener("click", () => {
      if (p.characters.length <= 1) {
        showToast("Cần giữ lại ít nhất 1 nhân vật.", "error");
        return;
      }
      if (!confirm(`Xóa nhân vật "${ch.name}"? Các câu thoại của nhân vật này sẽ chuyển cho nhân vật đầu tiên.`)) return;
      p.characters = p.characters.filter((c) => c.id !== ch.id);
      const fallbackId = p.characters[0].id;
      for (const s of p.segments) {
        if (s.speaker_id === ch.id) s.speaker_id = fallbackId;
      }
      state.dirty = true;
      renderStudio();
    });

    frag.appendChild(card);
  }
  list.appendChild(frag);
}

function renderSegments() {
  const p = state.project;
  const list = $("segmentsList");
  list.innerHTML = "";
  const charMap = Object.fromEntries(p.characters.map((c) => [c.id, c]));
  const frag = document.createDocumentFragment();

  for (const seg of p.segments) {
    const ch = charMap[seg.speaker_id] || { name: seg.speaker_id, color: "#6366f1" };
    const slotDur = Math.max(0.2, seg.end_sec - seg.start_sec);
    const syl = countSyllables(seg.vi_text);
    const sylPerSec = syl / slotDur;
    const isTight = sylPerSec > 5.8;

    const card = document.createElement("div");
    card.className = "seg-card";
    card.dataset.segId = String(seg.id);
    card.style.borderLeftColor = ch.color || "#6366f1";

    const speakerOptions = p.characters
      .map((c) => {
        const gIcon = c.gender === "female" ? "♀ " : c.gender === "child" ? "🧒 " : c.gender === "male" ? "♂ " : "";
        return `<option value="${escapeAttr(c.id)}" ${c.id === seg.speaker_id ? "selected" : ""}>${gIcon}${escapeHtml(c.name)}</option>`;
      })
      .join("");

    const speedNote = seg.speed_applied && seg.speed_applied > 1.02 ? ` • ${seg.speed_applied.toFixed(2)}x` : "";

    card.innerHTML = `
      <div class="seg-header">
        <div class="seg-left-meta">
          <span class="seg-id">#${seg.id}</span>
          <button type="button" class="time-pill seek-btn" title="Nhảy video tới mốc này">▶ ${fmtTime(seg.start_sec)} → ${fmtTime(seg.end_sec)}</button>
          <div class="time-inputs">
            <input type="number" step="0.1" min="0" class="start-inp" value="${seg.start_sec}" title="Bắt đầu (giây)" />
            <span>-</span>
            <input type="number" step="0.1" min="0" class="end-inp" value="${seg.end_sec}" title="Kết thúc (giây)" />
          </div>
          <select class="seg-speaker-select">${speakerOptions}</select>
        </div>
        <span class="fit-badge ${isTight ? "fit-tight" : "fit-ok"}" title="${syl} từ trong ${slotDur.toFixed(1)}s">
          ${isTight ? "⚡ Hơi dài (tự khớp)" : "✓ Khớp nhịp"}${speedNote}
        </span>
      </div>
      ${seg.zh_text ? `<div class="seg-zh">🇨🇳 ${escapeHtml(seg.zh_text)}</div>` : ""}
      <textarea class="seg-vi-input" rows="2">${escapeHtml(seg.vi_text)}</textarea>
      <div class="seg-footer">
        <input type="text" class="seg-style-input" value="${escapeAttr(seg.emotion_style || "")}" placeholder="Cảm xúc TTS (vd: angry, cheerful, whisper...)" />
        <div class="seg-actions">
          <button type="button" class="btn btn-secondary btn-sm play-seg-btn" title="Nghe thử giọng câu này">🔊 Nghe</button>
          <button type="button" class="btn btn-danger-ghost btn-sm del-seg-btn" title="Xóa câu này">✕</button>
        </div>
      </div>
    `;

    card.querySelector(".seek-btn").addEventListener("click", () => {
      const vid = $("studioVideo");
      vid.currentTime = seg.start_sec;
      vid.play().catch(() => {});
    });

    card.querySelector(".start-inp").addEventListener("change", (e) => {
      seg.start_sec = Math.max(0, Number(e.target.value) || 0);
      state.dirty = true;
      renderTimeline();
    });

    card.querySelector(".end-inp").addEventListener("change", (e) => {
      seg.end_sec = Math.max(seg.start_sec + 0.2, Number(e.target.value) || seg.start_sec + 1);
      state.dirty = true;
      renderTimeline();
    });

    card.querySelector(".seg-speaker-select").addEventListener("change", (e) => {
      seg.speaker_id = e.target.value;
      state.dirty = true;
      renderStudio();
    });

    card.querySelector(".seg-vi-input").addEventListener("input", (e) => {
      seg.vi_text = e.target.value;
      state.dirty = true;
    });

    card.querySelector(".seg-style-input").addEventListener("input", (e) => {
      seg.emotion_style = e.target.value;
      state.dirty = true;
    });

    card.querySelector(".play-seg-btn").addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      btn.textContent = "⏳";
      try {
        if (state.dirty) await saveProjectEdits(false);
        const engine = $("dubTtsEngine").value;
        const chObj = state.project.characters.find((c) => c.id === seg.speaker_id);
        const res = await apiFetch(`/api/projects/${p.id}/segments/${seg.id}/preview`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            api_key: getApiKey() || null,
            voice_id: chObj?.voice_id || "Kore",
            tts_engine: engine,
            text: seg.vi_text,
            style: seg.emotion_style || "natural conversational",
            gender: chObj?.gender || "unknown",
            edge_pitch: chObj?.edge_pitch || "+0Hz",
            edge_rate: chObj?.edge_rate || "+0%",
          }),
        });
        playAudioUrl(res.audio_url);
      } catch (err) {
        showError(err.message);
      } finally {
        btn.disabled = false;
        btn.textContent = "🔊 Nghe";
      }
    });

    card.querySelector(".del-seg-btn").addEventListener("click", () => {
      p.segments = p.segments.filter((s) => s.id !== seg.id);
      state.dirty = true;
      renderStudio();
    });

    frag.appendChild(card);
  }
  list.appendChild(frag);
}

function playAudioUrl(url) {
  const audio = $("previewAudio");
  audio.src = `${url}?t=${Date.now()}`;
  audio.play().catch((err) => showError(`Không phát được âm thanh: ${err.message}`));
}

function escapeHtml(str) {
  return String(str || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function escapeAttr(str) {
  return escapeHtml(str).replaceAll("'", "&#39;");
}

document.addEventListener("DOMContentLoaded", initApp);
