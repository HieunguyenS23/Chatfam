import { GoogleGenAI, InteractionWebRTCTransport } from "https://esm.sh/@google/genai@>=3.11.0";

const STORAGE_KEY_FAMILY = "tcgd_family_prefs_v2";
const STORAGE_KEY_TRANSCRIPTS = "tcgd_saved_transcripts_v1";
const STORAGE_KEY_MEMORY = "tcgd_long_term_memory_v1";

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
  captionPrevWrap: document.getElementById("captionPrevWrap"),
  captionPrevRole: document.getElementById("captionPrevRole"),
  captionPrevText: document.getElementById("captionPrevText"),
  captionRole: document.getElementById("captionRole"),
  captionSavedPill: document.getElementById("captionSavedPill"),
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
  familyUnlockedWrap: document.getElementById("familyUnlockedWrap"),
  tabBtnProfile: document.getElementById("tabBtnProfile"),
  tabBtnMemory: document.getElementById("tabBtnMemory"),
  familyMemoryCount: document.getElementById("familyMemoryCount"),
  tabBtnTranscripts: document.getElementById("tabBtnTranscripts"),
  familyTranscriptCount: document.getElementById("familyTranscriptCount"),
  familySettingsForm: document.getElementById("familySettingsForm"),
  cfgChuNhiAge: document.getElementById("cfgChuNhiAge"),
  cfgChuNhiHealth: document.getElementById("cfgChuNhiHealth"),
  cfgChuNhiNotes: document.getElementById("cfgChuNhiNotes"),
  cfgCoMyAge: document.getElementById("cfgCoMyAge"),
  cfgCoMyHealth: document.getElementById("cfgCoMyHealth"),
  cfgCoMyNotes: document.getElementById("cfgCoMyNotes"),
  cfgChildName: document.getElementById("cfgChildName"),
  cfgChildPhone: document.getElementById("cfgChildPhone"),
  cfgVoice: document.getElementById("cfgVoice"),
  cfgSpeed: document.getElementById("cfgSpeed"),
  cfgReminders: document.getElementById("cfgReminders"),
  familySaveStatus: document.getElementById("familySaveStatus"),
  familyMemoryPane: document.getElementById("familyMemoryPane"),
  btnClearAllMemory: document.getElementById("btnClearAllMemory"),
  memoryAddForm: document.getElementById("memoryAddForm"),
  memoryPersonSelect: document.getElementById("memoryPersonSelect"),
  memoryFactInput: document.getElementById("memoryFactInput"),
  btnAddMemoryFact: document.getElementById("btnAddMemoryFact"),
  memoryTopicsWrap: document.getElementById("memoryTopicsWrap"),
  memoryTopicsList: document.getElementById("memoryTopicsList"),
  familyMemoryList: document.getElementById("familyMemoryList"),
  familyTranscriptsPane: document.getElementById("familyTranscriptsPane"),
  btnClearAllTranscripts: document.getElementById("btnClearAllTranscripts"),
  familyTranscriptsList: document.getElementById("familyTranscriptsList"),
};

const state = {
  mode: "idle", // idle | connecting | listening | speaking
  speaker: "both",
  serverConfig: {
    configured: true,
    serverStorage: false,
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
    chuNhiAge: "Khoảng 60 tuổi",
    chuNhiHealth: "",
    chuNhiNotes: "",
    coMyAge: "Khoảng 60 tuổi",
    coMyHealth: "",
    coMyNotes: "",
    dailyReminders: "",
  },
  savedTranscripts: [],
  longTermMemory: {
    facts: [],
    ongoingTopics: [],
    updatedAt: 0,
  },
  memoryConsolidating: false,
  pendingConsolidationPromise: null,
  lastConsolidatedTurnCount: 0,
  transcriptStreams: new Map(), // transcript_id -> { role, finalText, interimText }
  activeSessionLog: null, // { sessionUid, speaker, title, startedAt, turns: [] }
  activeTurn: null, // { role: 'user'|'model', segments: Map<string, string>, startedAt }
  lastUserLine: "",
  mediaStream: null,
  session: null,
  clientAi: null,
  interactionId: "",
  wakeLock: null,
  userStopping: false,
};

function loadLocalData() {
  try {
    const rawP = localStorage.getItem(STORAGE_KEY_FAMILY) || localStorage.getItem("tcgd_family_prefs_v1");
    if (rawP) {
      const parsed = JSON.parse(rawP);
      if (parsed && typeof parsed === "object") {
        state.prefs = { ...state.prefs, ...parsed };
      }
    }
  } catch {}
  try {
    const rawT = localStorage.getItem(STORAGE_KEY_TRANSCRIPTS);
    if (rawT) {
      const parsedT = JSON.parse(rawT);
      if (Array.isArray(parsedT)) {
        state.savedTranscripts = parsedT.slice(0, 30);
      }
    }
  } catch {}
  try {
    const rawM = localStorage.getItem(STORAGE_KEY_MEMORY);
    if (rawM) {
      const parsedM = JSON.parse(rawM);
      if (parsedM && typeof parsedM === "object") {
        state.longTermMemory = {
          facts: Array.isArray(parsedM.facts) ? parsedM.facts.slice(0, 60) : [],
          ongoingTopics: Array.isArray(parsedM.ongoingTopics) ? parsedM.ongoingTopics.slice(0, 10) : [],
          updatedAt: Number(parsedM.updatedAt) || 0,
        };
      }
    }
  } catch {}
}

function saveLocalPrefs() {
  try {
    localStorage.setItem(STORAGE_KEY_FAMILY, JSON.stringify(state.prefs));
  } catch {}
}

function saveLocalTranscripts() {
  try {
    localStorage.setItem(STORAGE_KEY_TRANSCRIPTS, JSON.stringify(state.savedTranscripts.slice(0, 30)));
  } catch {}
}

function saveLocalMemory() {
  try {
    localStorage.setItem(STORAGE_KEY_MEMORY, JSON.stringify(state.longTermMemory));
  } catch {}
  if (els.familyMemoryCount) {
    els.familyMemoryCount.textContent = String((state.longTermMemory.facts || []).length);
  }
}

function mergeLongTermMemory(incoming) {
  if (!incoming || typeof incoming !== "object") return;
  const incFacts = Array.isArray(incoming.facts) ? incoming.facts : [];
  const curFacts = Array.isArray(state.longTermMemory.facts) ? state.longTermMemory.facts : [];
  const seen = new Set();
  const mergedFacts = [];
  for (const f of [...incFacts, ...curFacts]) {
    if (!f || !f.fact) continue;
    const norm = String(f.fact).toLowerCase().replace(/\s+/g, " ").trim();
    if (!norm || seen.has(norm)) continue;
    seen.add(norm);
    mergedFacts.push(f);
    if (mergedFacts.length >= 60) break;
  }
  const incTopics = Array.isArray(incoming.ongoingTopics) ? incoming.ongoingTopics : [];
  const curTopics = Array.isArray(state.longTermMemory.ongoingTopics) ? state.longTermMemory.ongoingTopics : [];
  const seenT = new Set();
  const mergedTopics = [];
  for (const t of [...incTopics, ...curTopics]) {
    const clean = String(t || "").trim();
    const norm = clean.toLowerCase().replace(/\s+/g, " ");
    if (!norm || seenT.has(norm)) continue;
    seenT.add(norm);
    mergedTopics.push(clean);
    if (mergedTopics.length >= 10) break;
  }
  state.longTermMemory = {
    facts: mergedFacts,
    ongoingTopics: mergedTopics,
    updatedAt: Math.max(Number(incoming.updatedAt) || 0, Number(state.longTermMemory.updatedAt) || 0, Math.floor(Date.now() / 1000)),
  };
  saveLocalMemory();
}

function getEffectiveChildPhone() {
  return (state.prefs.childPhone || state.serverConfig.childPhone || "").replace(/[^\d+]/g, "");
}

function getEffectiveChildName() {
  return (state.prefs.childName || state.serverConfig.childName || "").trim();
}

function getSpeakerLabel(sp = state.speaker) {
  if (sp === "chu_nhi") return "Chú Nhị";
  if (sp === "co_my") return "Cô Mỹ";
  return "Chú Nhị & Cô Mỹ";
}

function formatDateTimeVi(unixSec) {
  try {
    const d = new Date((Number(unixSec) || Math.floor(Date.now() / 1000)) * 1000);
    const hh = String(d.getHours()).padStart(2, "0");
    const mm = String(d.getMinutes()).padStart(2, "0");
    const dd = String(d.getDate()).padStart(2, "0");
    const mo = String(d.getMonth() + 1).padStart(2, "0");
    return `${hh}:${mm} • ${dd}/${mo}/${d.getFullYear()}`;
  } catch {
    return "";
  }
}

function buildRecentMemoryForPrompt() {
  const recent = (state.savedTranscripts || []).slice(0, 5);
  if (!recent.length) return "";
  const lines = [];
  recent.forEach((sess) => {
    const turns = Array.isArray(sess.turns) ? sess.turns : [];
    const header = sess.title || formatDateTimeVi(sess.startedAt);
    const dialogue = [];
    if (sess.summary) dialogue.push(`Tóm tắt: ${sess.summary}`);
    turns.slice(-10).forEach((t) => {
      const who = t.speakerLabel || (t.role === "user" ? getSpeakerLabel(sess.speaker) : "Con");
      dialogue.push(`${who}: ${String(t.text || "").slice(0, 220)}`);
    });
    if (dialogue.length) {
      lines.push(`- [${header}]\n  ${dialogue.join("\n  ").slice(0, 900)}`);
    }
  });
  return lines.join("\n").slice(0, 3400);
}

function renderGreetingAndPhone() {
  const hour = new Date().getHours();
  let period = "buổi sáng";
  if (hour >= 11 && hour < 14) period = "buổi trưa";
  else if (hour >= 14 && hour < 18) period = "buổi chiều";
  else if (hour >= 18 || hour < 5) period = "buổi tối";

  if (els.greetingSub) els.greetingSub.textContent = `Dạ con chào ${period}`;
  if (els.greetingTitle) els.greetingTitle.textContent = getSpeakerLabel(state.speaker);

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

function renderLiveCaption({ roleLabel, text, isUser = false, showPrev = false, saved = false }) {
  if (els.captionRole) els.captionRole.textContent = roleLabel;
  if (els.captionText) els.captionText.textContent = text;
  if (els.captionSavedPill) els.captionSavedPill.classList.toggle("hidden", !saved);
  if (els.captionPrevWrap && els.captionPrevText && els.captionPrevRole) {
    const hasPrev = Boolean(showPrev && state.lastUserLine);
    els.captionPrevWrap.classList.toggle("hidden", !hasPrev);
    if (hasPrev) {
      els.captionPrevRole.textContent = `${getSpeakerLabel(state.speaker)} vừa nói:`;
      els.captionPrevText.textContent = state.lastUserLine;
    }
  }
  if (els.captionCard) {
    els.captionCard.classList.toggle("is-user", isUser);
    els.captionCard.classList.toggle("is-model-live", !isUser && state.mode !== "idle");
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

/* ---------- Full-Turn Transcript Accumulator & Auto-Save to Profile ---------- */

function joinSegmentsText(segmentsMap) {
  const parts = [];
  for (const seg of segmentsMap.values()) {
    const clean = String(seg || "").trim();
    if (clean) parts.push(clean);
  }
  return parts.join(" ").replace(/\s+([.,!?;:])/g, "$1").trim();
}

function appendFinalChunk(existing, incoming) {
  const cur = String(existing || "");
  const inc = String(incoming || "");
  if (!inc) return cur;
  if (!cur) return inc;
  // If server resends a full cumulative transcript starting with existing text, replace instead of duplicating
  if (inc.length >= cur.length && inc.startsWith(cur)) return inc;
  if (cur.endsWith(inc)) return cur;
  const needSpace = !/\s$/.test(cur) && !/^[\s.,!?;:)]/.test(inc);
  return cur + (needSpace ? " " : "") + inc;
}

function buildStreamDisplayText(stream) {
  if (!stream) return "";
  const fin = String(stream.finalText || "").trim();
  const inter = String(stream.interimText || "").trim();
  if (!fin) return inter;
  if (!inter) return fin;
  if (inter.startsWith(fin)) return inter;
  if (fin.endsWith(inter)) return fin;
  return `${fin} ${inter}`;
}

function persistActiveSessionLog() {
  const log = state.activeSessionLog;
  if (!log || !Array.isArray(log.turns) || !log.turns.length) return;

  const userMsgs = log.turns.filter((t) => t.role === "user").map((t) => t.text);
  const summary = userMsgs.length
    ? userMsgs.slice(-3).join(" • ").slice(0, 400)
    : log.turns[0].text.slice(0, 260);
  const record = {
    sessionUid: log.sessionUid,
    speaker: log.speaker,
    title: log.title,
    startedAt: log.startedAt,
    updatedAt: Math.floor(Date.now() / 1000),
    summary,
    turns: log.turns.slice(-100),
  };

  // Update localStorage archive immediately (newest on top)
  const rest = state.savedTranscripts.filter((s) => s.sessionUid !== record.sessionUid);
  state.savedTranscripts = [record, ...rest].slice(0, 30);
  saveLocalTranscripts();
  if (els.familyMemoryCount) {
    els.familyMemoryCount.textContent = String((state.longTermMemory.facts || []).length);
  }
  if (els.familyTranscriptCount) {
    els.familyTranscriptCount.textContent = String(state.savedTranscripts.length);
  }

  // Also sync to backend DB if available (non-blocking)
  fetch("/api/family/transcripts", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(record),
    keepalive: true,
  }).catch(() => {});
}

async function consolidateSessionMemory({ force = false, keepalive = false, logSnapshot = null } = {}) {
  const log = logSnapshot || state.activeSessionLog;
  if (!log || !Array.isArray(log.turns) || !log.turns.length) return;

  const totalTurns = log.turns.length;
  const userTurnCount = log.turns.filter((t) => t.role === "user").length;
  // Only skip if there are literally no user turns AND not forcing at session end with multiple turns
  if (userTurnCount === 0 && !(force && totalTurns >= 2)) return;
  if (!force) {
    if (state.memoryConsolidating) return;
    // Continuously consolidate after every 2+ new turns during a conversation
    if (totalTurns - state.lastConsolidatedTurnCount < 2) return;
  } else if (totalTurns <= state.lastConsolidatedTurnCount && !keepalive) {
    return;
  }

  state.memoryConsolidating = true;
  state.lastConsolidatedTurnCount = totalTurns;

  const payload = {
    sessionUid: log.sessionUid,
    speaker: log.speaker,
    title: log.title,
    startedAt: log.startedAt,
    turns: log.turns.slice(-40),
    existingMemory: state.longTermMemory,
    profile: state.prefs,
  };

  const runPromise = (async () => {
    try {
      const resp = await fetch("/api/family/memory/consolidate", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(payload),
        keepalive: Boolean(keepalive),
      });
      if (keepalive) return;
      const data = await resp.json().catch(() => null);
      if (resp.ok && data && data.ok && data.memory) {
        state.longTermMemory = {
          facts: Array.isArray(data.memory.facts) ? data.memory.facts : state.longTermMemory.facts,
          ongoingTopics: Array.isArray(data.memory.ongoingTopics) ? data.memory.ongoingTopics : state.longTermMemory.ongoingTopics,
          updatedAt: Number(data.memory.updatedAt) || Math.floor(Date.now() / 1000),
        };
        saveLocalMemory();
        if (data.sessionSummary) {
          const idx = state.savedTranscripts.findIndex((s) => s.sessionUid === log.sessionUid);
          if (idx >= 0) {
            state.savedTranscripts[idx] = { ...state.savedTranscripts[idx], summary: data.sessionSummary };
            saveLocalTranscripts();
          }
        }
        if (els.captionSavedPill) {
          const totalFacts = (state.longTermMemory.facts || []).length;
          els.captionSavedPill.textContent =
            data.newFactsCount > 0
              ? `Đã ghi nhớ +${data.newFactsCount} ý mới`
              : totalFacts > 0
              ? `Đã lưu • Nhớ ${totalFacts} ý`
              : "Đã lưu vào hồ sơ";
          els.captionSavedPill.classList.remove("hidden");
        }
      }
    } catch {
    } finally {
      state.memoryConsolidating = false;
      if (state.pendingConsolidationPromise === runPromise) {
        state.pendingConsolidationPromise = null;
      }
    }
  })();

  state.pendingConsolidationPromise = runPromise;
  return runPromise;
}

function finalizeActiveTurn() {
  const turn = state.activeTurn;
  state.activeTurn = null;
  if (!turn || !state.activeSessionLog) return;
  const fullText = joinSegmentsText(turn.segments);
  if (!fullText) return;

  const role = turn.role;
  const speakerLabel = role === "user" ? getSpeakerLabel(state.activeSessionLog.speaker) : "Con";
  if (role === "user") {
    state.lastUserLine = fullText;
  }

  // Avoid duplicate adjacent identical turn
  const turns = state.activeSessionLog.turns;
  const prev = turns[turns.length - 1];
  if (!prev || prev.role !== role || prev.text !== fullText) {
    turns.push({
      role,
      speakerLabel,
      text: fullText,
      ts: Math.floor(Date.now() / 1000),
    });
  }

  persistActiveSessionLog();
  if (els.captionSavedPill) els.captionSavedPill.textContent = "Đã lưu vào hồ sơ";
  renderLiveCaption({
    roleLabel: role === "user" ? `${speakerLabel} nói` : "Con trả lời",
    text: fullText,
    isUser: role === "user",
    showPrev: role === "model",
    saved: true,
  });
  // Continuously consolidate durable memory every few turns in background
  consolidateSessionMemory({ force: false });
}

function extractEventPiece(event) {
  if (!event || typeof event !== "object") return "";
  if (typeof event.text === "string") return event.text;
  if (typeof event.delta === "string") return event.delta;
  if (event.delta && typeof event.delta.text === "string") return event.delta.text;
  return "";
}

function resolveTranscriptRole(event, tid) {
  const rawSource = String(event.source || event.role || "").trim().toLowerCase();
  if (rawSource === "user" || rawSource === "input") return "user";
  if (rawSource === "model" || rawSource === "assistant" || rawSource === "output") return "model";
  const existingStream = state.transcriptStreams.get(tid);
  if (existingStream && existingStream.role) return existingStream.role;
  if (state.activeTurn && state.activeTurn.segments.has(tid)) return state.activeTurn.role;
  return "model";
}

function handleTranscriptEvent(event) {
  const et = event && event.event_type;
  const tid = String(event.transcript_id || (event.source ? `${event.source}_0` : "stream_0"));
  const role = resolveTranscriptRole(event, tid);
  const piece = extractEventPiece(event);
  const tType = String(event.transcription_type || "").toLowerCase();

  // Track per-transcript_id stream state because .delta / .stop omit event.source!
  let stream = state.transcriptStreams.get(tid);
  if (!stream || et === "output.transcript.start") {
    stream = { role, finalText: "", interimText: "" };
    state.transcriptStreams.set(tid, stream);
  } else {
    stream.role = role;
  }

  if (piece) {
    if (tType === "interim") {
      stream.interimText = piece;
    } else {
      stream.finalText = appendFinalChunk(stream.finalText, piece);
      stream.interimText = "";
    }
  } else if (et === "output.transcript.stop" && stream.interimText && !stream.finalText) {
    stream.finalText = stream.interimText;
    stream.interimText = "";
  }

  if (state.activeTurn && state.activeTurn.role !== role) {
    finalizeActiveTurn();
  }
  if (!state.activeTurn) {
    state.activeTurn = {
      role,
      segments: new Map(),
      startedAt: Math.floor(Date.now() / 1000),
    };
  }

  const streamText = buildStreamDisplayText(stream);
  if (streamText) {
    state.activeTurn.segments.set(tid, streamText);
  }

  if (et === "output.transcript.stop") {
    state.transcriptStreams.delete(tid);
    // Persist user speech immediately as soon as the user's transcript stream ends
    if (role === "user") {
      finalizeActiveTurn();
      return;
    }
  }

  const fullTurnText = joinSegmentsText(state.activeTurn.segments);
  if (!fullTurnText) return;

  if (role === "user") {
    state.lastUserLine = fullTurnText;
    renderLiveCaption({
      roleLabel: `${getSpeakerLabel(state.speaker)} đang nói`,
      text: fullTurnText,
      isUser: true,
      showPrev: false,
      saved: false,
    });
  } else {
    setMode("speaking");
    renderLiveCaption({
      roleLabel: "Con trả lời",
      text: fullTurnText,
      isUser: false,
      showPrev: true,
      saved: false,
    });
  }
}

/* ---------- Wake Lock & iOS Audio ---------- */

async function acquireWakeLock() {
  try {
    if ("wakeLock" in navigator && navigator.wakeLock && !state.wakeLock) {
      state.wakeLock = await navigator.wakeLock.request("screen");
      state.wakeLock.addEventListener("release", () => {
        state.wakeLock = null;
      });
    }
  } catch {}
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
  } catch {}
}

function cleanupMediaAndSession({ completeServer = false } = {}) {
  finalizeActiveTurn();
  const finalLogSnapshot = state.activeSessionLog
    ? { ...state.activeSessionLog, turns: [...(state.activeSessionLog.turns || [])] }
    : null;
  if (finalLogSnapshot && finalLogSnapshot.turns.length) {
    consolidateSessionMemory({ force: true, logSnapshot: finalLogSnapshot });
  }
  const sess = state.session;
  state.session = null;
  state.clientAi = null;
  state.interactionId = "";
  state.activeSessionLog = null;
  state.transcriptStreams.clear();
  state.lastConsolidatedTurnCount = 0;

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
          finalizeActiveTurn();
          setMode("listening");
        } else if (st === "failed") {
          setError("Kết nối bị gián đoạn. Chú cô bấm lại nút xanh để trò chuyện tiếp ạ.");
          break;
        }
      } else if (et === "output.interrupted") {
        finalizeActiveTurn();
        setMode("listening");
      } else if (
        et === "output.transcript.start" ||
        et === "output.transcript.delta" ||
        et === "output.transcript.stop"
      ) {
        handleTranscriptEvent(event);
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
  state.lastUserLine = "";
  state.activeTurn = null;
  state.transcriptStreams.clear();

  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    setError("Trình duyệt chưa hỗ trợ micro. Trên iPhone, chú cô hãy mở bằng Safari qua địa chỉ HTTPS ạ.");
    return;
  }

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
    // Wait briefly if a memory consolidation from the previous call is still finishing
    if (state.pendingConsolidationPromise) {
      await Promise.race([
        state.pendingConsolidationPromise.catch(() => {}),
        new Promise((r) => setTimeout(r, 2500)),
      ]);
    }
    const resp = await fetch("/api/live/session", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({
        speaker: state.speaker,
        voice: state.prefs.voice || state.serverConfig.defaultVoice || "Fola",
        speedMode: state.prefs.speedMode || "slow",
        chuNhiAge: state.prefs.chuNhiAge || "",
        chuNhiHealth: state.prefs.chuNhiHealth || "",
        chuNhiNotes: state.prefs.chuNhiNotes || "",
        coMyAge: state.prefs.coMyAge || "",
        coMyHealth: state.prefs.coMyHealth || "",
        coMyNotes: state.prefs.coMyNotes || "",
        dailyReminders: state.prefs.dailyReminders || "",
        childName: getEffectiveChildName(),
        longTermMemory: state.longTermMemory,
        recentMemory: buildRecentMemoryForPrompt(),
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

    const nowSec = Math.floor(Date.now() / 1000);
    state.lastConsolidatedTurnCount = 0;
    state.activeSessionLog = {
      sessionUid: `sess_${nowSec}_${Math.random().toString(36).slice(2, 7)}`,
      speaker: state.speaker,
      title: `Trò chuyện với ${getSpeakerLabel(state.speaker)} (${formatDateTimeVi(nowSec)})`,
      startedAt: nowSec,
      turns: [],
    };
    state.clientAi = clientAi;
    state.interactionId = data.interactionId;
    state.session = session;
    await acquireWakeLock();
    setMode("listening");
    renderLiveCaption({
      roleLabel: "Con đang chào...",
      text: "Đang mở lời chào chú Nhị & cô Mỹ ạ...",
      isUser: false,
      showPrev: false,
      saved: false,
    });

    runReceiveLoop(session);
    if (data.greetingPrompt && typeof session.send === "function") {
      try {
        await session.send(data.greetingPrompt);
      } catch {}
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
  renderLiveCaption({
    roleLabel: "Đã tạm dừng",
    text: "Nội dung cuộc trò chuyện đã được lưu vào Hồ sơ. Khi nào muốn nói tiếp, chú cô chỉ cần bấm lại nút xanh ở trên ạ.",
    isUser: false,
    showPrev: false,
    saved: state.savedTranscripts.length > 0,
  });
}

/* ---------- Family Profile & Transcripts Modal ---------- */

function switchFamilyTab(tabName) {
  const isProfile = tabName === "profile";
  const isMemory = tabName === "memory";
  const isTranscripts = tabName === "transcripts";

  if (els.tabBtnProfile) {
    els.tabBtnProfile.classList.toggle("is-active", isProfile);
    els.tabBtnProfile.setAttribute("aria-selected", isProfile ? "true" : "false");
  }
  if (els.tabBtnMemory) {
    els.tabBtnMemory.classList.toggle("is-active", isMemory);
    els.tabBtnMemory.setAttribute("aria-selected", isMemory ? "true" : "false");
  }
  if (els.tabBtnTranscripts) {
    els.tabBtnTranscripts.classList.toggle("is-active", isTranscripts);
    els.tabBtnTranscripts.setAttribute("aria-selected", isTranscripts ? "true" : "false");
  }
  if (els.familySettingsForm) els.familySettingsForm.classList.toggle("hidden", !isProfile);
  if (els.familyMemoryPane) els.familyMemoryPane.classList.toggle("hidden", !isMemory);
  if (els.familyTranscriptsPane) els.familyTranscriptsPane.classList.toggle("hidden", !isTranscripts);
  if (isMemory) renderLongTermMemoryList();
  if (isTranscripts) renderSavedTranscriptsList();
}

function getPersonBadgeInfo(person) {
  if (person === "chu_nhi") return { label: "Chú Nhị", cls: "is-chu-nhi" };
  if (person === "co_my") return { label: "Cô Mỹ", cls: "is-co-my" };
  return { label: "Gia đình", cls: "is-family" };
}

function syncMemoryToServer() {
  fetch("/api/family/memory", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(state.longTermMemory),
  }).catch(() => {});
}

function renderLongTermMemoryList() {
  const facts = Array.isArray(state.longTermMemory.facts) ? state.longTermMemory.facts : [];
  const topics = Array.isArray(state.longTermMemory.ongoingTopics) ? state.longTermMemory.ongoingTopics : [];

  if (els.familyMemoryCount) {
    els.familyMemoryCount.textContent = String(facts.length);
  }
  if (els.memoryTopicsWrap && els.memoryTopicsList) {
    els.memoryTopicsList.textContent = "";
    els.memoryTopicsWrap.classList.toggle("hidden", topics.length === 0);
    topics.forEach((tp) => {
      const li = document.createElement("li");
      li.textContent = tp;
      els.memoryTopicsList.appendChild(li);
    });
  }
  if (!els.familyMemoryList) return;
  els.familyMemoryList.textContent = "";

  if (!facts.length) {
    const empty = document.createElement("div");
    empty.className = "transcript-empty";
    empty.textContent =
      "Chưa có ghi nhớ tự động nào. Khi chú Nhị & cô Mỹ trò chuyện, trợ lý sẽ tự rút ra thông tin quan trọng và lưu ở đây để lần sau không hỏi lại.";
    els.familyMemoryList.appendChild(empty);
    return;
  }

  facts.forEach((item) => {
    const row = document.createElement("div");
    row.className = "memory-fact-item";

    const body = document.createElement("div");
    body.className = "memory-fact-body";

    const badge = document.createElement("span");
    const info = getPersonBadgeInfo(item.person);
    badge.className = `memory-badge ${info.cls}`;
    badge.textContent = info.label;

    const text = document.createElement("div");
    text.className = "memory-fact-text";
    text.textContent = item.fact;

    body.appendChild(badge);
    body.appendChild(text);

    const btnDel = document.createElement("button");
    btnDel.type = "button";
    btnDel.className = "mini-btn is-del";
    btnDel.textContent = "Xóa";
    btnDel.addEventListener("click", () => {
      state.longTermMemory.facts = state.longTermMemory.facts.filter((f) => f.id !== item.id && f.fact !== item.fact);
      state.longTermMemory.updatedAt = Math.floor(Date.now() / 1000);
      saveLocalMemory();
      syncMemoryToServer();
      renderLongTermMemoryList();
    });

    row.appendChild(body);
    row.appendChild(btnDel);
    els.familyMemoryList.appendChild(row);
  });
}

function renderSavedTranscriptsList() {
  if (els.familyMemoryCount) {
    els.familyMemoryCount.textContent = String((state.longTermMemory.facts || []).length);
  }
  if (els.familyTranscriptCount) {
    els.familyTranscriptCount.textContent = String(state.savedTranscripts.length);
  }
  if (!els.familyTranscriptsList) return;
  els.familyTranscriptsList.textContent = "";
  if (!state.savedTranscripts.length) {
    const empty = document.createElement("div");
    empty.className = "transcript-empty";
    empty.textContent = "Chưa có nhật ký trò chuyện nào được lưu. Sau khi chú Nhị / cô Mỹ trò chuyện, transcript chính sẽ tự động lưu tại đây.";
    els.familyTranscriptsList.appendChild(empty);
    return;
  }

  state.savedTranscripts.forEach((sess) => {
    const card = document.createElement("article");
    card.className = "transcript-session-card";

    const head = document.createElement("div");
    head.className = "transcript-session-head";

    const info = document.createElement("div");
    const titleEl = document.createElement("div");
    titleEl.className = "transcript-session-title";
    titleEl.textContent = sess.title || `Cuộc trò chuyện • ${getSpeakerLabel(sess.speaker)}`;
    const metaEl = document.createElement("div");
    metaEl.className = "transcript-session-meta";
    const turnCount = Array.isArray(sess.turns) ? sess.turns.length : 0;
    metaEl.textContent = `${formatDateTimeVi(sess.updatedAt || sess.startedAt)} • ${turnCount} lượt nói`;
    info.appendChild(titleEl);
    info.appendChild(metaEl);

    const actions = document.createElement("div");
    actions.className = "transcript-session-actions";

    const btnCopy = document.createElement("button");
    btnCopy.type = "button";
    btnCopy.className = "mini-btn";
    btnCopy.textContent = "Sao chép";
    btnCopy.addEventListener("click", async () => {
      const txt = (sess.turns || [])
        .map((t) => `${t.speakerLabel || (t.role === "user" ? "Chú cô" : "Con")}: ${t.text}`)
        .join("\n\n");
      try {
        await navigator.clipboard.writeText(txt);
        btnCopy.textContent = "Đã chép";
        setTimeout(() => {
          btnCopy.textContent = "Sao chép";
        }, 1200);
      } catch {}
    });

    const btnDel = document.createElement("button");
    btnDel.type = "button";
    btnDel.className = "mini-btn is-del";
    btnDel.textContent = "Xóa";
    btnDel.addEventListener("click", () => {
      state.savedTranscripts = state.savedTranscripts.filter((x) => x.sessionUid !== sess.sessionUid);
      saveLocalTranscripts();
      fetch(`/api/family/transcripts/${encodeURIComponent(sess.sessionUid)}`, { method: "DELETE" }).catch(() => {});
      renderSavedTranscriptsList();
    });

    actions.appendChild(btnCopy);
    actions.appendChild(btnDel);
    head.appendChild(info);
    head.appendChild(actions);
    card.appendChild(head);

    const turnsBox = document.createElement("div");
    turnsBox.className = "transcript-turns-box";
    (sess.turns || []).forEach((t) => {
      const row = document.createElement("div");
      row.className = `transcript-turn-item ${t.role === "user" ? "is-user" : "is-model"}`;
      const who = document.createElement("div");
      who.className = "transcript-turn-who";
      who.textContent = t.speakerLabel || (t.role === "user" ? getSpeakerLabel(sess.speaker) : "Con");
      const body = document.createElement("div");
      body.textContent = t.text;
      row.appendChild(who);
      row.appendChild(body);
      turnsBox.appendChild(row);
    });
    card.appendChild(turnsBox);
    els.familyTranscriptsList.appendChild(card);
  });
}

function openFamilyModal() {
  if (!els.familyModal) return;
  if (els.familyPinForm) els.familyPinForm.classList.remove("hidden");
  if (els.familyUnlockedWrap) els.familyUnlockedWrap.classList.add("hidden");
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
  if (els.cfgChuNhiAge) els.cfgChuNhiAge.value = state.prefs.chuNhiAge || "";
  if (els.cfgChuNhiHealth) els.cfgChuNhiHealth.value = state.prefs.chuNhiHealth || "";
  if (els.cfgChuNhiNotes) els.cfgChuNhiNotes.value = state.prefs.chuNhiNotes || "";
  if (els.cfgCoMyAge) els.cfgCoMyAge.value = state.prefs.coMyAge || "";
  if (els.cfgCoMyHealth) els.cfgCoMyHealth.value = state.prefs.coMyHealth || "";
  if (els.cfgCoMyNotes) els.cfgCoMyNotes.value = state.prefs.coMyNotes || "";
  if (els.cfgChildName) els.cfgChildName.value = getEffectiveChildName();
  if (els.cfgChildPhone) els.cfgChildPhone.value = getEffectiveChildPhone();
  if (els.cfgSpeed) els.cfgSpeed.value = state.prefs.speedMode === "normal" ? "normal" : "slow";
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
  if (els.familyMemoryCount) {
    els.familyMemoryCount.textContent = String((state.longTermMemory.facts || []).length);
  }
  if (els.familyTranscriptCount) {
    els.familyTranscriptCount.textContent = String(state.savedTranscripts.length);
  }
}

function mergeServerTranscripts(serverList) {
  if (!Array.isArray(serverList) || !serverList.length) return;
  const byId = new Map();
  state.savedTranscripts.forEach((s) => byId.set(s.sessionUid, s));
  serverList.forEach((s) => {
    const prev = byId.get(s.sessionUid);
    if (!prev || (s.updatedAt || 0) >= (prev.updatedAt || 0)) {
      byId.set(s.sessionUid, s);
    }
  });
  state.savedTranscripts = Array.from(byId.values())
    .sort((a, b) => (b.updatedAt || b.startedAt || 0) - (a.updatedAt || a.startedAt || 0))
    .slice(0, 30);
  saveLocalTranscripts();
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
if (els.tabBtnProfile) els.tabBtnProfile.addEventListener("click", () => switchFamilyTab("profile"));
if (els.tabBtnMemory) els.tabBtnMemory.addEventListener("click", () => switchFamilyTab("memory"));
if (els.tabBtnTranscripts) els.tabBtnTranscripts.addEventListener("click", () => switchFamilyTab("transcripts"));

if (els.memoryAddForm) {
  els.memoryAddForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const fact = (els.memoryFactInput ? els.memoryFactInput.value : "").trim().slice(0, 220);
    if (!fact) return;
    const person = (els.memoryPersonSelect ? els.memoryPersonSelect.value : "family") || "family";
    const newFact = {
      id: `mem_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
      person,
      category: "personal",
      fact,
      updatedAt: Math.floor(Date.now() / 1000),
    };
    mergeLongTermMemory({ facts: [newFact], ongoingTopics: state.longTermMemory.ongoingTopics });
    syncMemoryToServer();
    if (els.memoryFactInput) els.memoryFactInput.value = "";
    renderLongTermMemoryList();
  });
}

if (els.btnClearAllMemory) {
  els.btnClearAllMemory.addEventListener("click", () => {
    const count = (state.longTermMemory.facts || []).length + (state.longTermMemory.ongoingTopics || []).length;
    if (!count) return;
    if (!window.confirm("Xóa toàn bộ trí nhớ tự động đã học của trợ lý?")) return;
    state.longTermMemory = { facts: [], ongoingTopics: [], updatedAt: Math.floor(Date.now() / 1000) };
    saveLocalMemory();
    syncMemoryToServer();
    renderLongTermMemoryList();
  });
}

if (els.btnClearAllTranscripts) {
  els.btnClearAllTranscripts.addEventListener("click", () => {
    if (!state.savedTranscripts.length) return;
    if (!window.confirm("Xóa toàn bộ nhật ký trò chuyện đã lưu?")) return;
    const toDelete = [...state.savedTranscripts];
    state.savedTranscripts = [];
    saveLocalTranscripts();
    toDelete.forEach((s) => {
      fetch(`/api/family/transcripts/${encodeURIComponent(s.sessionUid)}`, { method: "DELETE" }).catch(() => {});
    });
    renderSavedTranscriptsList();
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
      if (data.profile && typeof data.profile === "object") {
        state.prefs = { ...state.prefs, ...data.profile };
        saveLocalPrefs();
      }
      if (data.memory && typeof data.memory === "object") {
        mergeLongTermMemory(data.memory);
      }
      if (Array.isArray(data.transcripts)) {
        mergeServerTranscripts(data.transcripts);
      }
      populateFamilyForm();
      els.familyPinForm.classList.add("hidden");
      if (els.familyUnlockedWrap) els.familyUnlockedWrap.classList.remove("hidden");
      switchFamilyTab("profile");
    } catch {
      if (els.familyPinError) {
        els.familyPinError.textContent = "Không kiểm tra được mã PIN. Vui lòng thử lại.";
        els.familyPinError.classList.remove("hidden");
      }
    }
  });
}

if (els.familySettingsForm) {
  els.familySettingsForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    state.prefs.chuNhiAge = (els.cfgChuNhiAge ? els.cfgChuNhiAge.value : "").trim().slice(0, 30);
    state.prefs.chuNhiHealth = (els.cfgChuNhiHealth ? els.cfgChuNhiHealth.value : "").trim().slice(0, 500);
    state.prefs.chuNhiNotes = (els.cfgChuNhiNotes ? els.cfgChuNhiNotes.value : "").trim().slice(0, 500);
    state.prefs.coMyAge = (els.cfgCoMyAge ? els.cfgCoMyAge.value : "").trim().slice(0, 30);
    state.prefs.coMyHealth = (els.cfgCoMyHealth ? els.cfgCoMyHealth.value : "").trim().slice(0, 500);
    state.prefs.coMyNotes = (els.cfgCoMyNotes ? els.cfgCoMyNotes.value : "").trim().slice(0, 500);
    state.prefs.childName = (els.cfgChildName ? els.cfgChildName.value : "").trim().slice(0, 40);
    state.prefs.childPhone = (els.cfgChildPhone ? els.cfgChildPhone.value : "").replace(/[^\d+]/g, "").slice(0, 20);
    state.prefs.voice = (els.cfgVoice ? els.cfgVoice.value : "Fola").trim();
    state.prefs.speedMode = els.cfgSpeed && els.cfgSpeed.value === "normal" ? "normal" : "slow";
    state.prefs.dailyReminders = (els.cfgReminders ? els.cfgReminders.value : "").trim().slice(0, 500);

    saveLocalPrefs();
    renderGreetingAndPhone();

    try {
      await fetch("/api/family/profile", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(state.prefs),
      });
    } catch {}

    if (els.familySaveStatus) {
      els.familySaveStatus.textContent = "Đã lưu hồ sơ ba mẹ! Lần bấm nói chuyện tiếp theo AI sẽ ghi nhớ ngay.";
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

// Ensure memory & transcript are still consolidated if Safari is closed/backgrounded mid-chat
window.addEventListener("pagehide", () => {
  if (state.activeTurn) finalizeActiveTurn();
  if (state.activeSessionLog && state.activeSessionLog.turns && state.activeSessionLog.turns.length) {
    consolidateSessionMemory({ force: true, keepalive: true, logSnapshot: state.activeSessionLog });
  }
});

// Boot
async function init() {
  loadLocalData();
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
  } catch {}
}

init();
