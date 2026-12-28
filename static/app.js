import { GoogleGenAI, InteractionWebRTCTransport } from "https://esm.sh/@google/genai@>=3.11.0";

const STORAGE_KEY_FAMILY = "tcgd_family_prefs_v1";

const els = {
  greetingSub: document.getElementById("greetingSub"),
  greetingTitle: document.getElementById("greetingTitle"),
  speakerRow: document.getElementById("speakerRow"),
  orbWrap: document.getElementById("orbWrap"),
  btnTalk: document.getElementById("btnTalk"),
  orbIconMic: document.getElementById("orbIconMic"),
  orbIconStop: document.getElementById("orbIconStop"),
  orbLabel: document.getElementById("orbLabel"),
  statusBadge: document.getElementById("statusBadge"),
  statusText: document.getElementById("statusText"),
  errorBanner: document.getElementById("errorBanner"),
  captionCard: document.getElementById("captionCard"),
  captionRole: document.getElementById("captionRole"),
  captionText: document.getElementById("captionText"),
  btnCallChild: document.getElementById("btnCallChild"),
  btnCallChildText: document.getElementById("btnCallChildText"),
  remoteAudio: document.getElementById("remoteAudio"),
  btnOpenFamily: document.getElementById("btnOpenFamily"),
  btnCloseFamily: document.getElementById("btnCloseFamily"),
  familyModal: document.getElementById("familyModal"),
  familyPinForm: document.getElementById("familyPinForm"),
  familyPinInput: document.getElementById("familyPinInput"),
  familyPinError: document.getElementById("familyPinError"),
  familySettingsForm: document.getElementById("familySettingsForm"),
  cfgChildName: document.getElementById("cfgChildName"),
  cfgChildPhone: document.getElementById("cfgChildPhone"),
  cfgVoice: document.getElementById("cfgVoice"),
  cfgSpeed: document.getElementById("cfgSpeed"),
  cfgChuNhiNotes: document.getElementById("cfgChuNhiNotes"),
  cfgCoMyNotes: document.getElementById("cfgCoMyNotes"),
  cfgReminders: document.getElementById("cfgReminders"),
  familySaveStatus: document.getElementById("familySaveStatus"),
};

const state = {
  mode: "idle", // idle | connecting | listening | speaking
  speaker: "both",
  serverConfig: {
    configured: true,
    defaultVoice: "Fola",
    voices: ["Fola", "Aoede", "Kore", "Puck", "Charon", "Fenrir", "Leda", "Orus", "Zephyr"],
    childName: "",
    childPhone: "",
    period: "buổi sáng",
  },
  prefs: {
    childName: "",
    childPhone: "",
    voice: "Fola",
    speedMode: "slow",
    chuNhiNotes: "",
    coMyNotes: "",
    dailyReminders: "",
  },
  mediaStream: null,
  session: null,
  clientAi: null,
  interactionId: "",
  wakeLock: null,
  userStopping: false,
  transcripts: new Map(),
};

function loadPrefs() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY_FAMILY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === "object") {
        state.prefs = { ...state.prefs, ...parsed };
      }
    }
  } catch {
    // Ignore private mode storage errors
  }
}

function savePrefs() {
  try {
    localStorage.setItem(STORAGE_KEY_FAMILY, JSON.stringify(state.prefs));
  } catch {
    // Ignore storage errors
  }
}

function getEffectiveChildPhone() {
  return (state.prefs.childPhone || state.serverConfig.childPhone || "").replace(/[^\d+]/g, "");
}

function getEffectiveChildName() {
  return (state.prefs.childName || state.serverConfig.childName || "").trim();
}

function renderGreetingAndPhone() {
  const hour = new Date().getHours();
  let period = "buổi sáng";
  if (hour >= 11 && hour < 14) period = "buổi trưa";
  else if (hour >= 14 && hour < 18) period = "buổi chiều";
  else if (hour >= 18 || hour < 5) period = "buổi tối";

  if (els.greetingSub) {
    els.greetingSub.textContent = `Dạ con chào ${period}`;
  }
  if (els.greetingTitle) {
    if (state.speaker === "chu_nhi") els.greetingTitle.textContent = "Chú Nhị";
    else if (state.speaker === "co_my") els.greetingTitle.textContent = "Cô Mỹ";
    else els.greetingTitle.textContent = "Chú Nhị & Cô Mỹ";
  }

  const phone = getEffectiveChildPhone();
  const childName = getEffectiveChildName();
  if (els.btnCallChild) {
    if (phone) {
      els.btnCallChild.href = `tel:${phone}`;
      els.btnCallChild.classList.remove("hidden");
      if (els.btnCallChildText) {
        els.btnCallChildText.textContent = childName ? `Gọi cho ${childName} ngay` : "Gọi cho con ngay";
      }
    } else {
      els.btnCallChild.classList.add("hidden");
    }
  }
}

function setError(msg) {
  if (!els.errorBanner) return;
  if (msg) {
    els.errorBanner.textContent = msg;
    els.errorBanner.classList.remove("hidden");
  } else {
    els.errorBanner.textContent = "";
    els.errorBanner.classList.add("hidden");
  }
}

function setCaption(roleLabel, text, isUser = false) {
  if (els.captionRole) els.captionRole.textContent = roleLabel;
  if (els.captionText) els.captionText.textContent = text;
  if (els.captionCard) {
    els.captionCard.classList.toggle("is-user", isUser);
    els.captionCard.scrollTop = els.captionCard.scrollHeight;
  }
}

function setMode(nextMode, customStatus = "") {
  state.mode = nextMode;
  const isIdle = nextMode === "idle";
  const isConn = nextMode === "connecting";
  const isLive = nextMode === "listening" || nextMode === "speaking";

  if (els.orbWrap) {
    els.orbWrap.classList.toggle("is-listening", nextMode === "listening");
    els.orbWrap.classList.toggle("is-speaking", nextMode === "speaking");
  }
  if (els.btnTalk) {
    els.btnTalk.classList.toggle("is-connecting", isConn);
    els.btnTalk.classList.toggle("is-active", isLive);
    els.btnTalk.disabled = isConn;
    els.btnTalk.setAttribute(
      "aria-label",
      isLive ? "Bấm để dừng cuộc trò chuyện" : "Bấm để bắt đầu trò chuyện bằng giọng nói"
    );
  }
  if (els.orbIconMic) els.orbIconMic.classList.toggle("hidden", isLive);
  if (els.orbIconStop) els.orbIconStop.classList.toggle("hidden", !isLive);
  if (els.orbLabel) {
    els.orbLabel.textContent = isConn ? "ĐANG MỞ..." : isLive ? "DỪNG LẠI" : "BẤM ĐỂ NÓI";
  }

  if (els.speakerRow) {
    els.speakerRow.querySelectorAll(".speaker-pill").forEach((btn) => {
      btn.disabled = !isIdle;
    });
  }

  if (els.statusBadge) {
    els.statusBadge.classList.toggle("is-connecting", isConn);
    els.statusBadge.classList.toggle("is-listening", nextMode === "listening");
    els.statusBadge.classList.toggle("is-speaking", nextMode === "speaking");
  }

  if (els.statusText) {
    if (customStatus) {
      els.statusText.textContent = customStatus;
    } else if (isConn) {
      els.statusText.textContent = "Đang kết nối, chú cô đợi con 1 chút ạ...";
    } else if (nextMode === "speaking") {
      els.statusText.textContent = "Con đang nói chuyện cùng chú cô...";
    } else if (nextMode === "listening") {
      els.statusText.textContent = "Con đang lắng nghe, chú cô cứ nói tự nhiên ạ";
    } else {
      els.statusText.textContent = "Bấm 1 lần rồi cứ nói chuyện tự nhiên";
    }
  }
}

async function acquireWakeLock() {
  try {
    if ("wakeLock" in navigator && navigator.wakeLock && !state.wakeLock) {
      state.wakeLock = await navigator.wakeLock.request("screen");
      state.wakeLock.addEventListener("release", () => {
        state.wakeLock = null;
      });
    }
  } catch {
    // Wake Lock not supported or denied
  }
}

async function releaseWakeLock() {
  if (state.wakeLock) {
    try {
      await state.wakeLock.release();
    } catch {}
    state.wakeLock = null;
  }
}

function unlockIosAudioElement() {
  const el = els.remoteAudio;
  if (!el) return;
  try {
    el.muted = false;
    el.volume = 1.0;
    const p = el.play();
    if (p && typeof p.catch === "function") p.catch(() => {});
  } catch {
    // Ignore autoplay pre-unlock errors
  }
}

function cleanupMediaAndSession({ completeServer = false } = {}) {
  const sess = state.session;
  state.session = null;
  state.clientAi = null;
  state.interactionId = "";
  state.transcripts.clear();

  if (sess) {
    try {
      if (completeServer && typeof sess.complete === "function") {
        Promise.resolve(sess.complete()).catch(() => {
          try {
            sess.detach();
          } catch {}
        });
      } else if (typeof sess.detach === "function") {
        sess.detach();
      }
    } catch {}
  }

  if (state.mediaStream) {
    try {
      state.mediaStream.getTracks().forEach((t) => t.stop());
    } catch {}
    state.mediaStream = null;
  }

  if (els.remoteAudio) {
    try {
      els.remoteAudio.srcObject = null;
    } catch {}
  }
  releaseWakeLock();
}

async function runReceiveLoop(session) {
  let needsReconnect = false;
  try {
    for await (const event of session.receive()) {
      if (state.userStopping || state.session !== session) break;
      const et = event && event.event_type;

      if (et === "interaction.requires_reconnection") {
        needsReconnect = true;
        break;
      }

      if (et === "interaction.status_update") {
        const st = event.status;
        if (st === "in_progress") {
          setMode("speaking");
        } else if (st === "idle") {
          setMode("listening");
        } else if (st === "failed") {
          setError("Kết nối bị gián đoạn. Chú cô bấm lại nút xanh để trò chuyện tiếp ạ.");
          break;
        }
      } else if (et === "output.interrupted") {
        setMode("listening");
      } else if (et === "output.transcript.start" || et === "output.transcript.delta" || et === "output.transcript.stop") {
        const tid = String(event.transcript_id || event.source || "main");
        const src = event.source === "user" ? "user" : "model";
        const piece = String(event.text || event.delta || "");
        if (et === "output.transcript.start") {
          state.transcripts.set(tid, { src, text: piece });
        } else {
          const cur = state.transcripts.get(tid) || { src, text: "" };
          cur.text = event.transcription_type === "final" && piece ? piece : cur.text + piece;
          state.transcripts.set(tid, cur);
        }
        const entry = state.transcripts.get(tid);
        if (entry && entry.text.trim()) {
          if (entry.src === "model") {
            setMode("speaking");
            setCaption("Con nói", entry.text.trim(), false);
          } else {
            const who = state.speaker === "chu_nhi" ? "Chú Nhị" : state.speaker === "co_my" ? "Cô Mỹ" : "Chú cô";
            setCaption(who, entry.text.trim(), true);
          }
        }
      } else if (et === "error") {
        const msg = (event.error && event.error.message) || "Kết nối gặp trục trặc.";
        setError(msg);
      }
    }
  } catch {
    if (!state.userStopping && state.session === session) {
      needsReconnect = Boolean(state.interactionId && state.mediaStream && state.clientAi);
    }
  }

  if (state.userStopping) return;

  if (needsReconnect && state.interactionId && state.mediaStream && state.clientAi) {
    setMode("connecting", "Đang tự nối lại đường truyền, chú cô đợi chút ạ...");
    try {
      try {
        session.detach();
      } catch {}
      const transport = new InteractionWebRTCTransport({
        mediaStream: state.mediaStream,
        audioElement: els.remoteAudio,
      });
      const nextSession = await state.clientAi.interactions.connect(
        state.interactionId,
        { transport, api_version: "v1beta" },
        { timeout_ms: 30000 }
      );
      state.session = nextSession;
      setMode("listening");
      runReceiveLoop(nextSession);
      return;
    } catch {
      setError("Đường truyền tạm ngắt. Chú cô bấm nút xanh để nói chuyện lại ạ.");
    }
  }

  cleanupMediaAndSession({ completeServer: false });
  setMode("idle");
}

async function startConversation() {
  if (state.mode !== "idle") return;
  setError("");
  state.userStopping = false;

  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    setError("Trình duyệt chưa hỗ trợ micro. Trên iPhone, chú cô hãy mở bằng Safari qua địa chỉ HTTPS ạ.");
    return;
  }

  // Must happen synchronously in click gesture for iOS Safari audio playback
  unlockIosAudioElement();
  setMode("connecting");

  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
      video: false,
    });
    state.mediaStream = stream;
  } catch (err) {
    setMode("idle");
    const denied = err && (err.name === "NotAllowedError" || err.name === "PermissionDeniedError");
    setError(
      denied
        ? "Chưa cho phép dùng Micro. Chú cô bấm Cho phép (Allow) khi iPhone hỏi quyền Micro nhé."
        : "Không mở được Micro trên máy. Vui lòng kiểm tra lại và bấm thử lại."
    );
    return;
  }

  try {
    const resp = await fetch("/api/live/session", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({
        speaker: state.speaker,
        voice: state.prefs.voice || state.serverConfig.defaultVoice || "Fola",
        speedMode: state.prefs.speedMode || "slow",
        chuNhiNotes: state.prefs.chuNhiNotes || "",
        coMyNotes: state.prefs.coMyNotes || "",
        dailyReminders: state.prefs.dailyReminders || "",
        childName: getEffectiveChildName(),
      }),
    });
    const data = await resp.json().catch(() => ({ ok: false }));
    if (!resp.ok || !data.ok) {
      throw new Error(data.error || "Không tạo được phiên trò chuyện.");
    }

    const clientAi = new GoogleGenAI({
      apiKey: data.authToken,
      apiVersion: "v1beta",
    });
    const transport = new InteractionWebRTCTransport({
      mediaStream: state.mediaStream,
      audioElement: els.remoteAudio,
    });
    const session = await clientAi.interactions.connect(
      data.interactionId,
      { transport, api_version: "v1beta" },
      { timeout_ms: 30000 }
    );

    if (state.userStopping) {
      cleanupMediaAndSession({ completeServer: true });
      setMode("idle");
      return;
    }

    state.clientAi = clientAi;
    state.interactionId = data.interactionId;
    state.session = session;
    await acquireWakeLock();
    setMode("listening");
    setCaption("Con đang chào...", "Đang mở lời chào chú Nhị & cô Mỹ ạ...", false);

    // Start listening for events, then trigger a warm automatic opening greeting
    runReceiveLoop(session);
    if (data.greetingPrompt && typeof session.send === "function") {
      try {
        await session.send(data.greetingPrompt);
      } catch {
        // Non-fatal: user can simply speak right away
      }
    }
  } catch (err) {
    cleanupMediaAndSession({ completeServer: false });
    setMode("idle");
    setError((err && err.message) || "Không kết nối được lúc này. Chú cô bấm nút xanh thử lại ạ.");
  }
}

function stopConversation() {
  state.userStopping = true;
  cleanupMediaAndSession({ completeServer: true });
  setMode("idle");
  setCaption("Đã tạm dừng", "Khi nào muốn trò chuyện tiếp, chú cô chỉ cần bấm lại nút xanh ở trên ạ.", false);
}

// Family Settings Modal (PIN-locked)
function openFamilyModal() {
  if (!els.familyModal) return;
  if (els.familyPinForm) els.familyPinForm.classList.remove("hidden");
  if (els.familySettingsForm) els.familySettingsForm.classList.add("hidden");
  if (els.familyPinError) els.familyPinError.classList.add("hidden");
  if (els.familySaveStatus) els.familySaveStatus.classList.add("hidden");
  if (els.familyPinInput) els.familyPinInput.value = "";
  els.familyModal.classList.remove("hidden");
  setTimeout(() => {
    try {
      els.familyPinInput.focus();
    } catch {}
  }, 50);
}

function closeFamilyModal() {
  if (els.familyModal) els.familyModal.classList.add("hidden");
}

function populateFamilyForm() {
  if (els.cfgChildName) els.cfgChildName.value = getEffectiveChildName();
  if (els.cfgChildPhone) els.cfgChildPhone.value = getEffectiveChildPhone();
  if (els.cfgSpeed) els.cfgSpeed.value = state.prefs.speedMode === "normal" ? "normal" : "slow";
  if (els.cfgChuNhiNotes) els.cfgChuNhiNotes.value = state.prefs.chuNhiNotes || "";
  if (els.cfgCoMyNotes) els.cfgCoMyNotes.value = state.prefs.coMyNotes || "";
  if (els.cfgReminders) els.cfgReminders.value = state.prefs.dailyReminders || "";
  if (els.cfgVoice) {
    const voices = state.serverConfig.voices || ["Fola"];
    const curVoice = state.prefs.voice || state.serverConfig.defaultVoice || "Fola";
    els.cfgVoice.innerHTML = "";
    voices.forEach((v) => {
      const opt = document.createElement("option");
      opt.value = v;
      opt.textContent = v === "Fola" ? "Fola (Mặc định • Ấm áp)" : v;
      if (v === curVoice) opt.selected = true;
      els.cfgVoice.appendChild(opt);
    });
  }
}

// Event Bindings
if (els.btnTalk) {
  els.btnTalk.addEventListener("click", () => {
    if (state.mode === "idle") startConversation();
    else if (state.mode === "listening" || state.mode === "speaking") stopConversation();
  });
}

if (els.speakerRow) {
  els.speakerRow.addEventListener("click", (e) => {
    const btn = e.target.closest(".speaker-pill");
    if (!btn || btn.disabled) return;
    state.speaker = btn.dataset.speaker || "both";
    els.speakerRow.querySelectorAll(".speaker-pill").forEach((b) => {
      const active = b === btn;
      b.classList.toggle("is-active", active);
      b.setAttribute("aria-checked", active ? "true" : "false");
    });
    renderGreetingAndPhone();
  });
}

if (els.btnOpenFamily) els.btnOpenFamily.addEventListener("click", openFamilyModal);
if (els.btnCloseFamily) els.btnCloseFamily.addEventListener("click", closeFamilyModal);
if (els.familyModal) {
  els.familyModal.addEventListener("click", (e) => {
    if (e.target === els.familyModal) closeFamilyModal();
  });
}

if (els.familyPinForm) {
  els.familyPinForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (els.familyPinError) els.familyPinError.classList.add("hidden");
    const pin = (els.familyPinInput ? els.familyPinInput.value : "").trim();
    try {
      const resp = await fetch("/api/family/verify-pin", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ pin }),
      });
      const data = await resp.json().catch(() => ({ ok: false }));
      if (!resp.ok || !data.ok) {
        if (els.familyPinError) {
          els.familyPinError.textContent = data.error || "Mã PIN chưa đúng.";
          els.familyPinError.classList.remove("hidden");
        }
        return;
      }
      populateFamilyForm();
      els.familyPinForm.classList.add("hidden");
      if (els.familySettingsForm) els.familySettingsForm.classList.remove("hidden");
    } catch {
      if (els.familyPinError) {
        els.familyPinError.textContent = "Không kiểm tra được mã PIN. Vui lòng thử lại.";
        els.familyPinError.classList.remove("hidden");
      }
    }
  });
}

if (els.familySettingsForm) {
  els.familySettingsForm.addEventListener("submit", (e) => {
    e.preventDefault();
    state.prefs.childName = (els.cfgChildName ? els.cfgChildName.value : "").trim().slice(0, 40);
    state.prefs.childPhone = (els.cfgChildPhone ? els.cfgChildPhone.value : "").replace(/[^\d+]/g, "").slice(0, 20);
    state.prefs.voice = (els.cfgVoice ? els.cfgVoice.value : "Fola").trim();
    state.prefs.speedMode = els.cfgSpeed && els.cfgSpeed.value === "normal" ? "normal" : "slow";
    state.prefs.chuNhiNotes = (els.cfgChuNhiNotes ? els.cfgChuNhiNotes.value : "").trim().slice(0, 400);
    state.prefs.coMyNotes = (els.cfgCoMyNotes ? els.cfgCoMyNotes.value : "").trim().slice(0, 400);
    state.prefs.dailyReminders = (els.cfgReminders ? els.cfgReminders.value : "").trim().slice(0, 400);
    savePrefs();
    renderGreetingAndPhone();
    if (els.familySaveStatus) {
      els.familySaveStatus.textContent = "Đã lưu cài đặt gia đình! Lần bấm nói chuyện tiếp theo sẽ áp dụng ngay.";
      els.familySaveStatus.classList.remove("hidden");
    }
    setTimeout(closeFamilyModal, 900);
  });
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden && (state.mode === "listening" || state.mode === "speaking")) {
    acquireWakeLock();
  }
});

// Boot
async function init() {
  loadPrefs();
  renderGreetingAndPhone();
  try {
    const resp = await fetch("/api/config", { headers: { Accept: "application/json" } });
    const data = await resp.json().catch(() => null);
    if (resp.ok && data && data.ok) {
      state.serverConfig = { ...state.serverConfig, ...data };
      if (!state.prefs.voice && data.defaultVoice) state.prefs.voice = data.defaultVoice;
      renderGreetingAndPhone();
      if (!data.configured) {
        setError("Cần cấu hình GEMINI_API_KEY trên máy chủ để bắt đầu trò chuyện.");
      }
    }
  } catch {
    // Offline or starting up
  }
}

init();
