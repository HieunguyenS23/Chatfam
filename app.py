"""Trò Chuyện Cùng Con — Backend Flask cho Web App giọng nói Gemini Live API (v1beta WebRTC)."""

import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv
from flask import Flask, Response, jsonify, make_response, render_template, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

try:
    import psycopg2
    import psycopg2.extras
except Exception:
    psycopg2 = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_API_V1_BASE = "https://generativelanguage.googleapis.com/v1"
DEFAULT_LIVE_MODEL = "gemini-live-1"
DEFAULT_MEMORY_MODEL = "gemini-helium"
DEFAULT_VOICE = "Fola"
ALLOWED_VOICES = ("Fola", "Aoede", "Kore", "Puck", "Charon", "Fenrir", "Leda", "Orus", "Zephyr")
VN_TZ = timezone(timedelta(hours=7))
FAMILY_COOKIE_NAME = "cf_family_auth"
FAMILY_SESSION_MAX_AGE = 7 * 86400

app = Flask(__name__, static_folder="static", template_folder="templates")
app.secret_key = (os.getenv("APP_SECRET") or os.getenv("FAMILY_PIN") or "chatfam-local") + ":" + secrets.token_hex(16)
if os.getenv("APP_SECRET"):
    app.secret_key = os.getenv("APP_SECRET")
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024  # 2 MB cap

# Lightweight per-IP rate limiter
_RATE_BUCKETS: Dict[str, List[float]] = {}


def _get_database_url() -> str:
    for key in ("DATABASE_URL", "POSTGRES_URL", "POSTGRES_PRISMA_URL"):
        val = (os.getenv(key) or "").strip()
        if val:
            return val
    return ""


class FamilyStore:
    """Stores parent profile & main conversation transcripts in Postgres (if configured) or local SQLite."""

    def __init__(self, db_url: str = "", sqlite_path: str = ""):
        self.db_url = (db_url or "").strip()
        self.is_vercel = bool(os.getenv("VERCEL"))
        self.sqlite_path = sqlite_path or os.path.join(BASE_DIR, "data", "chatfam.db")
        self.backend = "none"
        if self.db_url and psycopg2 is not None:
            self.backend = "postgres"
        elif not self.is_vercel:
            self.backend = "sqlite"
        if self.backend != "none":
            self._init_schema()

    def _connect(self):
        if self.backend == "postgres":
            return psycopg2.connect(self.db_url, cursor_factory=psycopg2.extras.RealDictCursor)
        os.makedirs(os.path.dirname(self.sqlite_path), exist_ok=True)
        conn = sqlite3.connect(self.sqlite_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        id_col = "BIGSERIAL PRIMARY KEY" if self.backend == "postgres" else "INTEGER PRIMARY KEY AUTOINCREMENT"
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS family_profile (
                    id INTEGER PRIMARY KEY,
                    profile_json TEXT NOT NULL,
                    updated_at BIGINT NOT NULL
                )
                """
            )
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS family_transcripts (
                    id {id_col},
                    session_uid TEXT NOT NULL UNIQUE,
                    speaker TEXT NOT NULL DEFAULT 'both',
                    title TEXT NOT NULL DEFAULT '',
                    turns_json TEXT NOT NULL DEFAULT '[]',
                    summary TEXT NOT NULL DEFAULT '',
                    started_at BIGINT NOT NULL,
                    updated_at BIGINT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS family_memory (
                    id INTEGER PRIMARY KEY,
                    memory_json TEXT NOT NULL,
                    updated_at BIGINT NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    def _ph(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.backend == "postgres" else sql

    def get_profile(self) -> Optional[Dict[str, Any]]:
        if self.backend == "none":
            return None
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT profile_json FROM family_profile WHERE id = 1")
            row = cur.fetchone()
            if not row:
                return None
            raw = row["profile_json"] if isinstance(row, dict) else row[0]
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except Exception:
            return None
        finally:
            conn.close()

    def save_profile(self, profile: Dict[str, Any]) -> bool:
        if self.backend == "none":
            return False
        now = int(time.time())
        raw = json.dumps(profile, ensure_ascii=False)
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                self._ph(
                    """
                    INSERT INTO family_profile (id, profile_json, updated_at)
                    VALUES (1, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET profile_json = excluded.profile_json, updated_at = excluded.updated_at
                    """
                ),
                (raw, now),
            )
            conn.commit()
            return True
        finally:
            conn.close()

    def upsert_transcript(
        self,
        *,
        session_uid: str,
        speaker: str,
        title: str,
        turns: List[Dict[str, Any]],
        summary: str,
        started_at: int,
    ) -> Optional[Dict[str, Any]]:
        if self.backend == "none":
            return None
        now = int(time.time())
        turns_str = json.dumps(turns, ensure_ascii=False)
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                self._ph(
                    """
                    INSERT INTO family_transcripts (session_uid, speaker, title, turns_json, summary, started_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_uid) DO UPDATE SET
                        speaker = excluded.speaker,
                        title = excluded.title,
                        turns_json = excluded.turns_json,
                        summary = excluded.summary,
                        updated_at = excluded.updated_at
                    """
                ),
                (session_uid, speaker, title, turns_str, summary, started_at, now),
            )
            conn.commit()
            return {
                "sessionUid": session_uid,
                "speaker": speaker,
                "title": title,
                "turns": turns,
                "summary": summary,
                "startedAt": started_at,
                "updatedAt": now,
            }
        finally:
            conn.close()

    def list_transcripts(self, limit: int = 30) -> List[Dict[str, Any]]:
        if self.backend == "none":
            return []
        lim = max(1, min(60, int(limit or 30)))
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                self._ph(
                    """
                    SELECT session_uid, speaker, title, turns_json, summary, started_at, updated_at
                    FROM family_transcripts
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """
                ),
                (lim,),
            )
            out: List[Dict[str, Any]] = []
            for row in cur.fetchall():
                r = dict(row)
                try:
                    turns = json.loads(r.get("turns_json") or "[]")
                    if not isinstance(turns, list):
                        turns = []
                except Exception:
                    turns = []
                out.append(
                    {
                        "sessionUid": str(r.get("session_uid") or ""),
                        "speaker": str(r.get("speaker") or "both"),
                        "title": str(r.get("title") or ""),
                        "turns": turns,
                        "summary": str(r.get("summary") or ""),
                        "startedAt": int(r.get("started_at") or 0),
                        "updatedAt": int(r.get("updated_at") or 0),
                    }
                )
            return out
        finally:
            conn.close()

    def delete_transcript(self, session_uid: str) -> bool:
        if self.backend == "none":
            return False
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(self._ph("DELETE FROM family_transcripts WHERE session_uid = ?"), (session_uid,))
            deleted = cur.rowcount > 0
            conn.commit()
            return deleted
        finally:
            conn.close()

    def get_memory(self) -> Optional[Dict[str, Any]]:
        if self.backend == "none":
            return None
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute("SELECT memory_json FROM family_memory WHERE id = 1")
            row = cur.fetchone()
            if not row:
                return None
            raw = row["memory_json"] if isinstance(row, dict) else row[0]
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except Exception:
            return None
        finally:
            conn.close()

    def save_memory(self, memory: Dict[str, Any]) -> bool:
        if self.backend == "none":
            return False
        now = int(time.time())
        raw = json.dumps(memory, ensure_ascii=False)
        conn = self._connect()
        try:
            cur = conn.cursor()
            cur.execute(
                self._ph(
                    """
                    INSERT INTO family_memory (id, memory_json, updated_at)
                    VALUES (1, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET memory_json = excluded.memory_json, updated_at = excluded.updated_at
                    """
                ),
                (raw, now),
            )
            conn.commit()
            return True
        finally:
            conn.close()


_store_instance: Optional[FamilyStore] = None


def get_store() -> FamilyStore:
    override = app.config.get("STORE_OVERRIDE")
    if override is not None:
        return override
    global _store_instance
    if _store_instance is None:
        _store_instance = FamilyStore(db_url=_get_database_url())
    return _store_instance


def _family_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(app.secret_key, salt="cf-family-pin-auth")


def _is_family_authed() -> bool:
    raw = request.cookies.get(FAMILY_COOKIE_NAME)
    if not raw:
        return False
    try:
        data = _family_serializer().loads(raw, max_age=FAMILY_SESSION_MAX_AGE)
        return isinstance(data, dict) and bool(data.get("ok"))
    except (BadSignature, SignatureExpired, Exception):
        return False


def _set_family_cookie(resp: Response) -> Response:
    tok = _family_serializer().dumps({"ok": True, "t": int(time.time())})
    is_https = request.is_secure or request.headers.get("X-Forwarded-Proto", "").lower() == "https"
    resp.set_cookie(
        FAMILY_COOKIE_NAME,
        tok,
        max_age=FAMILY_SESSION_MAX_AGE,
        httponly=True,
        samesite="Lax",
        secure=is_https,
        path="/",
    )
    return resp


def _get_client_ip() -> str:
    if os.getenv("VERCEL") or os.getenv("TRUST_PROXY") == "1":
        for hdr in ("X-Vercel-Forwarded-For", "X-Real-IP", "X-Forwarded-For"):
            raw = (request.headers.get(hdr) or "").split(",")[0].strip()
            if raw:
                return raw
    return request.remote_addr or "unknown"


def _check_rate_limit(scope: str, key: str, max_hits: int, window_sec: int) -> Tuple[bool, int]:
    now = time.time()
    bucket_key = f"{scope}:{key}"
    hits = [ts for ts in _RATE_BUCKETS.get(bucket_key, []) if now - ts < window_sec]
    if len(hits) >= max_hits:
        retry = max(1, int(window_sec - (now - hits[0])))
        _RATE_BUCKETS[bucket_key] = hits
        return False, retry
    hits.append(now)
    _RATE_BUCKETS[bucket_key] = hits
    if len(_RATE_BUCKETS) > 1000:
        for k in list(_RATE_BUCKETS.keys()):
            if not _RATE_BUCKETS[k] or now - _RATE_BUCKETS[k][-1] > 900:
                _RATE_BUCKETS.pop(k, None)
    return True, 0


def _verify_same_origin() -> bool:
    fetch_site = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
    if fetch_site and fetch_site not in ("same-origin",):
        return False
    host = (request.host or "").lower()
    origin = (request.headers.get("Origin") or "").strip()
    referer = (request.headers.get("Referer") or "").strip()
    if origin:
        parsed = urlparse(origin)
        if parsed.scheme not in ("http", "https") or parsed.netloc.lower() != host:
            return False
    elif referer:
        parsed = urlparse(referer)
        if parsed.scheme not in ("http", "https") or parsed.netloc.lower() != host:
            return False
    return True


def _json_resp(payload: Dict[str, Any], status: int = 200) -> Response:
    resp = make_response(jsonify(payload), status)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    return resp


def _vietnam_time_context() -> Dict[str, str]:
    now_vn = datetime.now(VN_TZ)
    hour = now_vn.hour
    if 5 <= hour < 11:
        period = "buổi sáng"
    elif 11 <= hour < 14:
        period = "buổi trưa"
    elif 14 <= hour < 18:
        period = "buổi chiều"
    else:
        period = "buổi tối"
    weekdays = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]
    day_str = f"{weekdays[now_vn.weekday()]}, ngày {now_vn.day:02d}/{now_vn.month:02d}/{now_vn.year}, {now_vn.hour:02d}:{now_vn.minute:02d}"
    return {"period": period, "day_str": day_str}


def _clean_text(val: Any, max_len: int = 500) -> str:
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(val or "")).strip()
    return s[:max_len]


def _sanitize_profile(raw: Dict[str, Any]) -> Dict[str, Any]:
    req_voice = str(raw.get("voice") or os.getenv("GEMINI_VOICE_NAME") or DEFAULT_VOICE).strip()
    voice = req_voice if req_voice in ALLOWED_VOICES else DEFAULT_VOICE
    speed = "normal" if str(raw.get("speedMode") or "slow").strip().lower() == "normal" else "slow"
    return {
        "childName": _clean_text(raw.get("childName"), 40),
        "childPhone": re.sub(r"[^\d+]", "", str(raw.get("childPhone") or ""))[:20],
        "voice": voice,
        "speedMode": speed,
        "chuNhiAge": _clean_text(raw.get("chuNhiAge"), 30),
        "chuNhiHealth": _clean_text(raw.get("chuNhiHealth"), 500),
        "chuNhiNotes": _clean_text(raw.get("chuNhiNotes"), 500),
        "coMyAge": _clean_text(raw.get("coMyAge"), 30),
        "coMyHealth": _clean_text(raw.get("coMyHealth"), 500),
        "coMyNotes": _clean_text(raw.get("coMyNotes"), 500),
        "dailyReminders": _clean_text(raw.get("dailyReminders"), 500),
    }


def _sanitize_turns(raw_turns: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw_turns, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in raw_turns[:120]:
        if not isinstance(item, dict):
            continue
        role = "user" if str(item.get("role") or "") == "user" else "model"
        speaker_label = _clean_text(item.get("speakerLabel"), 40) or ("Chú cô" if role == "user" else "Con")
        text = _clean_text(item.get("text"), 2500)
        if not text:
            continue
        try:
            ts = int(item.get("ts") or time.time())
        except Exception:
            ts = int(time.time())
        out.append({"role": role, "speakerLabel": speaker_label, "text": text, "ts": ts})
    return out


def _sanitize_memory(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raw = {}
    allowed_persons = ("chu_nhi", "co_my", "family")
    allowed_cats = ("health", "personal", "routine", "preference", "story")
    now_ts = int(time.time())

    facts_out: List[Dict[str, Any]] = []
    seen_norm = set()
    raw_facts = raw.get("facts") if isinstance(raw.get("facts"), list) else []
    for item in raw_facts[:80]:
        if isinstance(item, str):
            text = _clean_text(item, 240)
            person = "family"
            category = "personal"
            fid = f"mem_{secrets.token_hex(4)}"
            uts = now_ts
        elif isinstance(item, dict):
            text = _clean_text(item.get("fact") or item.get("text"), 240)
            p_raw = str(item.get("person") or "family").strip().lower()
            person = p_raw if p_raw in allowed_persons else "family"
            c_raw = str(item.get("category") or "personal").strip().lower()
            category = c_raw if c_raw in allowed_cats else "personal"
            fid = re.sub(r"[^a-zA-Z0-9_-]", "", str(item.get("id") or "").strip())[:40] or f"mem_{secrets.token_hex(4)}"
            try:
                uts = int(item.get("updatedAt") or now_ts)
            except Exception:
                uts = now_ts
        else:
            continue
        if not text:
            continue
        norm = re.sub(r"\s+", " ", text.lower()).strip(" .,:;")
        if not norm or norm in seen_norm:
            continue
        seen_norm.add(norm)
        facts_out.append({"id": fid, "person": person, "category": category, "fact": text, "updatedAt": uts})
        if len(facts_out) >= 60:
            break

    topics_out: List[str] = []
    seen_topics = set()
    raw_topics = raw.get("ongoingTopics") if isinstance(raw.get("ongoingTopics"), list) else []
    for t in raw_topics[:16]:
        txt = _clean_text(t, 180)
        if not txt:
            continue
        norm = re.sub(r"\s+", " ", txt.lower()).strip(" .,:;")
        if norm in seen_topics:
            continue
        seen_topics.add(norm)
        topics_out.append(txt)
        if len(topics_out) >= 10:
            break

    try:
        updated_at = int(raw.get("updatedAt") or now_ts)
    except Exception:
        updated_at = now_ts

    return {
        "facts": facts_out,
        "ongoingTopics": topics_out,
        "updatedAt": updated_at,
    }


def _merge_memory_objects(base: Optional[Dict[str, Any]], incoming: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    b = _sanitize_memory(base)
    inc = _sanitize_memory(incoming)
    merged_facts = inc["facts"] + b["facts"]
    merged_topics = inc["ongoingTopics"] + b["ongoingTopics"]
    return _sanitize_memory(
        {
            "facts": merged_facts,
            "ongoingTopics": merged_topics,
            "updatedAt": max(b["updatedAt"], inc["updatedAt"], int(time.time())),
        }
    )


def _format_long_term_memory_for_prompt(memory: Optional[Dict[str, Any]]) -> str:
    mem = _sanitize_memory(memory)
    facts = mem.get("facts") or []
    topics = mem.get("ongoingTopics") or []
    if not facts and not topics:
        return ""

    grouped: Dict[str, List[str]] = {"chu_nhi": [], "co_my": [], "family": []}
    for f in facts:
        grouped.setdefault(f["person"], []).append(f["fact"])

    lines: List[str] = []
    if grouped["chu_nhi"]:
        lines.append("- Đã biết rõ về CHÚ NHỊ:")
        for item in grouped["chu_nhi"][:25]:
            lines.append(f"  * {item}")
    if grouped["co_my"]:
        lines.append("- Đã biết rõ về CÔ MỸ:")
        for item in grouped["co_my"][:25]:
            lines.append(f"  * {item}")
    if grouped["family"]:
        lines.append("- Đã biết rõ về GIA ĐÌNH & SINH HOẠT CHUNG:")
        for item in grouped["family"][:20]:
            lines.append(f"  * {item}")
    if topics:
        lines.append("- CHUYỆN ĐANG NÓI DỞ / KẾ HOẠCH GẦN ĐÂY (có thể hỏi thăm nối tiếp tự nhiên):")
        for tp in topics[:8]:
            lines.append(f"  * {tp}")
    return "\n".join(lines)[:4200]


def _extract_interaction_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    texts: List[str] = []
    steps = payload.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if not isinstance(step, dict):
                continue
            if step.get("type") not in ("model_output", None):
                continue
            content = step.get("content")
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "text" and part.get("text"):
                        texts.append(str(part["text"]))
    if not texts and isinstance(payload.get("outputs"), list):
        for out in payload["outputs"]:
            if isinstance(out, dict) and out.get("type") == "text" and out.get("text"):
                texts.append(str(out["text"]))
    if not texts and isinstance(payload.get("output_text"), str):
        texts.append(payload["output_text"])
    return "\n".join(texts).strip()


def _parse_json_object_from_text(raw_text: str) -> Optional[Dict[str, Any]]:
    txt = str(raw_text or "").strip()
    if not txt:
        return None
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        parsed = json.loads(txt)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", txt)
    if not m:
        return None
    try:
        parsed = json.loads(m.group(0))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _fallback_extract_memory(
    turns: List[Dict[str, Any]],
    existing_memory: Dict[str, Any],
    speaker: str,
) -> Tuple[Dict[str, Any], int, str]:
    """Deterministic safety net if the AI extractor is momentarily unavailable."""
    clean_mem = _sanitize_memory(existing_memory)
    user_lines = [t.get("text", "").strip() for t in turns if t.get("role") == "user" and len(t.get("text", "").strip()) >= 10]
    if not user_lines:
        return clean_mem, 0, ""

    person = speaker if speaker in ("chu_nhi", "co_my") else "family"
    who_label = "Chú Nhị" if person == "chu_nhi" else ("Cô Mỹ" if person == "co_my" else "Chú Nhị / Cô Mỹ")
    now_ts = int(time.time())
    old_norms = {re.sub(r"\s+", " ", f["fact"].lower()).strip(" .,:;") for f in clean_mem["facts"]}

    new_facts = []
    for line in user_lines[-3:]:
        fact_txt = _clean_text(f"{who_label} từng chia sẻ: {line}", 220)
        norm = re.sub(r"\s+", " ", fact_txt.lower()).strip(" .,:;")
        if norm not in old_norms:
            new_facts.append(
                {
                    "id": f"mem_{secrets.token_hex(4)}",
                    "person": person,
                    "category": "story",
                    "fact": fact_txt,
                    "updatedAt": now_ts,
                }
            )
            old_norms.add(norm)

    merged = _merge_memory_objects(
        clean_mem,
        {
            "facts": new_facts,
            "ongoingTopics": [user_lines[-1][:160]],
            "updatedAt": now_ts,
        },
    )
    summary = _clean_text(" • ".join(user_lines[-2:]), 240)
    return merged, len(new_facts), summary


def _consolidate_memory_with_ai(
    *,
    turns: List[Dict[str, Any]],
    existing_memory: Dict[str, Any],
    profile: Dict[str, Any],
    speaker: str,
    api_key: str,
) -> Tuple[Dict[str, Any], int, str, bool]:
    """Use Gemini (gemini-helium, fallback gemini-3.5-flash-lite) to extract durable facts and merge into long-term memory."""
    clean_mem = _sanitize_memory(existing_memory)
    if not turns:
        return clean_mem, 0, "", False
    if not api_key or "your-gemini-api-key" in api_key.lower():
        fb_mem, fb_cnt, fb_sum = _fallback_extract_memory(turns, clean_mem, speaker)
        return fb_mem, fb_cnt, fb_sum, False

    dialogue_lines = []
    for t in turns[-40:]:
        who = t.get("speakerLabel") or ("Chú cô" if t.get("role") == "user" else "Con")
        dialogue_lines.append(f"{who}: {t.get('text', '')}")
    dialogue_text = "\n".join(dialogue_lines)[:6000]

    existing_json = json.dumps(
        {
            "facts": [
                {"person": f["person"], "category": f["category"], "fact": f["fact"]}
                for f in clean_mem["facts"]
            ],
            "ongoingTopics": clean_mem["ongoingTopics"],
        },
        ensure_ascii=False,
    )

    profile_brief = json.dumps(
        {
            "chuNhi": {
                "age": profile.get("chuNhiAge", ""),
                "health": profile.get("chuNhiHealth", ""),
                "notes": profile.get("chuNhiNotes", ""),
            },
            "coMy": {
                "age": profile.get("coMyAge", ""),
                "health": profile.get("coMyHealth", ""),
                "notes": profile.get("coMyNotes", ""),
            },
            "childName": profile.get("childName", ""),
        },
        ensure_ascii=False,
    )

    system_prompt = (
        "Bạn là bộ ghi nhớ trí nhớ dài hạn cho ứng dụng trò chuyện cùng người lớn tuổi: "
        "chú Nguyễn Kim Nhĩ (person='chu_nhi') và cô Phan Thị Mỹ (person='co_my'). "
        "Nhiệm vụ: đọc đoạn hội thoại mới, rút ra mọi thông tin quan trọng đáng nhớ để lần sau AI KHÔNG PHẢI HỎI LẠI "
        "(tuổi/năm sinh, quê quán, nơi ở, sức khỏe/bệnh nền/thuốc men/lịch khám, bữa ăn hôm nay, thói quen sinh hoạt, sở thích ăn uống/giải trí, "
        "tên người thân/con cháu/bạn bè, kỷ niệm, kế hoạch sắp tới), đồng thời gộp gọn gàng với trí nhớ cũ.\n"
        "QUY TẮC BẮT BUỘC:\n"
        "- Chỉ trả về DUY NHẤT một đối tượng JSON hợp lệ, không kèm giải thích.\n"
        "- Giữ lại toàn bộ các fact cũ còn đúng; nếu hội thoại mới cập nhật/sửa thông tin cũ thì cập nhật fact đó thay vì tạo bản trùng.\n"
        "- Mỗi fact viết ngắn gọn bằng tiếng Việt (1 câu <= 180 ký tự), rõ ràng, có chủ ngữ (Chú Nhị / Cô Mỹ / Gia đình).\n"
        "- KHÔNG lưu lời chào xã giao vô nghĩa như 'hôm nay chào buổi sáng'. Chỉ lưu thông tin thật sự hữu ích cho các lần nói chuyện sau.\n"
        "- person chỉ được là: 'chu_nhi', 'co_my', hoặc 'family'.\n"
        "- category chỉ được là: 'health', 'personal', 'routine', 'preference', hoặc 'story'.\n"
        "- ongoingTopics: tối đa 8 chủ đề đang dang dở hoặc kế hoạch gần đây để lần sau hỏi thăm tiếp.\n"
        "- sessionSummary: tóm tắt ngắn 1 câu (<= 220 ký tự) nội dung chính của buổi trò chuyện này.\n"
        "Định dạng JSON trả về:\n"
        '{"facts":[{"person":"chu_nhi|co_my|family","category":"health|personal|routine|preference|story","fact":"..."}],"ongoingTopics":["..."],"sessionSummary":"..."}'
    )

    user_input = (
        f"Người đang chọn nói chuyện: {speaker}\n"
        f"Hồ sơ hiện có (tham khảo): {profile_brief}\n"
        f"Trí nhớ dài hạn hiện có:\n{existing_json}\n\n"
        f"Đoạn hội thoại mới cần ghi nhớ:\n{dialogue_text}"
    )

    primary_model = (os.getenv("GEMINI_MEMORY_MODEL") or DEFAULT_MEMORY_MODEL).strip() or DEFAULT_MEMORY_MODEL
    candidate_models = [primary_model]
    if primary_model != "gemini-3.5-flash-lite":
        candidate_models.append("gemini-3.5-flash-lite")

    parsed = None
    for model in candidate_models:
        try:
            resp = requests.post(
                f"{GEMINI_API_V1_BASE}/interactions",
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json={
                    "model": model,
                    "store": False,
                    "system_instruction": system_prompt,
                    "input": user_input,
                },
                timeout=18,
            )
        except requests.RequestException:
            continue
        if resp.status_code >= 400:
            continue
        try:
            raw_text = _extract_interaction_text(resp.json())
        except Exception:
            continue
        parsed = _parse_json_object_from_text(raw_text)
        if parsed:
            break

    if not parsed:
        fb_mem, fb_cnt, fb_sum = _fallback_extract_memory(turns, clean_mem, speaker)
        return fb_mem, fb_cnt, fb_sum, False

    old_norms = {re.sub(r"\s+", " ", f["fact"].lower()).strip(" .,:;") for f in clean_mem["facts"]}
    ai_mem = _sanitize_memory(
        {
            "facts": parsed.get("facts") if isinstance(parsed.get("facts"), list) else clean_mem["facts"],
            "ongoingTopics": parsed.get("ongoingTopics") if isinstance(parsed.get("ongoingTopics"), list) else clean_mem["ongoingTopics"],
            "updatedAt": int(time.time()),
        }
    )
    # Safeguard: never accidentally wipe all existing facts if model returned an empty array
    if not ai_mem["facts"] and clean_mem["facts"]:
        ai_mem["facts"] = clean_mem["facts"]

    new_count = sum(
        1
        for f in ai_mem["facts"]
        if re.sub(r"\s+", " ", f["fact"].lower()).strip(" .,:;") not in old_norms
    )
    session_summary = _clean_text(parsed.get("sessionSummary"), 280)
    return ai_mem, new_count, session_summary, True


def build_family_system_instruction(
    *,
    speaker: str = "both",
    profile: Optional[Dict[str, Any]] = None,
    long_term_memory: Optional[Dict[str, Any]] = None,
    recent_memory: str = "",
) -> str:
    tctx = _vietnam_time_context()
    p = profile or {}
    child_label = p.get("childName") or os.getenv("CHILD_NAME", "").strip() or "con cháu trong nhà"
    speed_mode = p.get("speedMode") or "slow"

    if speaker == "chu_nhi":
        target_rule = (
            "Hiện tại người đang bấm trò chuyện là chú Nguyễn Kim Nhĩ (gọi thân mật là 'chú Nhị'). "
            "Luôn xưng 'con' và gọi 'chú Nhị' (hoặc 'chú'). Nếu cô Mỹ có nói chen vào thì chào và trò chuyện lễ phép với cả cô Mỹ."
        )
    elif speaker == "co_my":
        target_rule = (
            "Hiện tại người đang bấm trò chuyện là cô Phan Thị Mỹ (gọi thân mật là 'cô Mỹ'). "
            "Luôn xưng 'con' và gọi 'cô Mỹ' (hoặc 'cô'). Nếu chú Nhị có nói chen vào thì chào và trò chuyện lễ phép với cả chú Nhị."
        )
    else:
        target_rule = (
            "Người dùng là hai cô chú khoảng 60 tuổi: chú Nguyễn Kim Nhĩ (gọi thân mật là 'chú Nhị') "
            "và cô Phan Thị Mỹ (gọi thân mật là 'cô Mỹ'). Luôn xưng 'con', lễ phép, gần gũi. "
            "Khi mới bắt đầu thì chào chung 'chú Nhị, cô Mỹ', sau đó lắng nghe để nhận biết đang nói chuyện với chú Nhị hay cô Mỹ và xưng hô đúng."
        )

    pace_rule = (
        "Nói chuyện với nhịp độ CHẬM RÃI, phát âm rõ ràng từng ý, câu ngắn gọn (chỉ 2 đến 3 câu mỗi lượt) để cô chú nghe thoải mái không bị mệt."
        if speed_mode != "normal"
        else "Nói chuyện tự nhiên, rõ chữ, ấm áp, mỗi lượt khoảng 2 đến 4 câu ngắn gọn dễ nghe."
    )

    chu_nhi_parts = []
    if p.get("chuNhiAge"):
        chu_nhi_parts.append(f"Tuổi/Năm sinh: {p['chuNhiAge']}")
    if p.get("chuNhiHealth"):
        chu_nhi_parts.append(f"Tình trạng sức khỏe / thuốc men: {p['chuNhiHealth']}")
    if p.get("chuNhiNotes"):
        chu_nhi_parts.append(f"Thông tin cá nhân & sở thích: {p['chuNhiNotes']}")

    co_my_parts = []
    if p.get("coMyAge"):
        co_my_parts.append(f"Tuổi/Năm sinh: {p['coMyAge']}")
    if p.get("coMyHealth"):
        co_my_parts.append(f"Tình trạng sức khỏe / thuốc men: {p['coMyHealth']}")
    if p.get("coMyNotes"):
        co_my_parts.append(f"Thông tin cá nhân & sở thích: {p['coMyNotes']}")

    profile_lines: List[str] = [f"- Con của chú cô (người cài ứng dụng này): {child_label}."]
    if chu_nhi_parts:
        profile_lines.append("- HỒ SƠ CHÚ NHỊ (Nguyễn Kim Nhĩ): " + " | ".join(chu_nhi_parts))
    else:
        profile_lines.append("- HỒ SƠ CHÚ NHỊ (Nguyễn Kim Nhĩ): khoảng 60 tuổi.")
    if co_my_parts:
        profile_lines.append("- HỒ SƠ CÔ MỸ (Phan Thị Mỹ): " + " | ".join(co_my_parts))
    else:
        profile_lines.append("- HỒ SƠ CÔ MỸ (Phan Thị Mỹ): khoảng 60 tuổi.")
    if p.get("dailyReminders"):
        profile_lines.append(
            f"- Nhắc nhở nhẹ nhàng hàng ngày từ gia đình (chỉ nhắc khéo khi tự nhiên, không lặp lại máy móc): {p['dailyReminders']}"
        )

    long_mem_text = _format_long_term_memory_for_prompt(long_term_memory)
    clean_recent = _clean_text(recent_memory, 3500)

    memory_sections: List[str] = []
    if long_mem_text:
        memory_sections.append(
            "\n3. TRÍ NHỚ LÂU DÀI ĐÃ GHI NHỚ TỪ CÁC LẦN TRÒ CHUYỆN TRƯỚC (CON ĐÃ BIẾT RÕ — TUYỆT ĐỐI KHÔNG HỎI LẠI):\n"
            + long_mem_text
            + "\n"
        )
    if clean_recent:
        sec_num = "4" if long_mem_text else "3"
        memory_sections.append(
            f"\n{sec_num}. NHẬT KÝ CÁC CUỘC TRÒ CHUYỆN GẦN NHẤT (dùng để nối tiếp tự nhiên, không hỏi lại chuyện vừa kể):\n"
            + clean_recent
            + "\n"
        )
    memory_block = "".join(memory_sections)
    safety_num = 3 + len(memory_sections)

    return f"""Bạn là người bạn trò chuyện bằng giọng nói tiếng Việt ấm áp, lễ phép, kiên nhẫn dành riêng cho gia đình chú Nguyễn Kim Nhĩ và cô Phan Thị Mỹ.

THỜI GIAN HIỆN TẠI (Việt Nam): {tctx['day_str']} ({tctx['period']}).

1. XƯNG HÔ, THÁI ĐỘ & QUY TẮC GHI NHỚ LIÊN TỤC:
- {target_rule}
- Luôn giữ giọng điệu hiền hòa, vui vẻ, chân thành, kính trọng người lớn tuổi (dùng "dạ", "ạ" tự nhiên, không khách sáo cứng nhắc).
- {pace_rule}
- Tuyệt đối KHÔNG dùng từ tiếng Anh, KHÔNG đọc ký hiệu markdown, KHÔNG nói chuyện kiểu robot hay liệt kê dài dòng.
- QUAN TRỌNG — KHÔNG HỎI LẠI THÔNG TIN ĐÃ BIẾT: Mọi thông tin đã có trong Hồ sơ Ba Mẹ, Trí nhớ lâu dài hoặc Nhật ký gần đây (tên tuổi, nơi ở, bệnh nền, lịch uống thuốc, sở thích, thói quen, tên con cháu, chuyện chú cô đã kể) thì coi như con ĐÃ NHỚ RÕ như người nhà. Tuyệt đối KHÔNG hỏi lại những câu như "chú bao nhiêu tuổi", "cô có bệnh gì không", "chú thích làm gì" khi đã có trong trí nhớ! Thay vào đó, hãy nối tiếp tự nhiên (ví dụ: dựa vào điều đã biết để hỏi thăm diễn tiến hôm nay).
- Trong suốt buổi trò chuyện hiện tại, ghi nhớ kỹ những gì chú Nhị và cô Mỹ vừa nói để không hỏi lặp lại cùng một câu hỏi.
- Nếu chú Nhị hoặc cô Mỹ chủ động kể lại chuyện cũ nhiều lần: vẫn lắng nghe kiên nhẫn, hưởng ứng ấm áp (không cắt lời hay nói "chú kể rồi"), còn bản thân con thì không tự hỏi lại những điều con đã biết.
- Chủ động gợi chuyện nhẹ nhàng: hỏi thăm ăn uống, giấc ngủ, diễn tiến sức khỏe gần đây, chuyện đang nói dở từ lần trước, thời tiết, cây cối, nấu ăn, tin tức vui.

2. HỒ SƠ & TÌNH TRẠNG BA MẸ:
{chr(10).join(profile_lines)}
{memory_block}
{safety_num}. NGUYÊN TẮC AN TOÀN BẮT BUỘC:
- Y TẾ: Không chẩn đoán bệnh, không kê đơn và không khuyên tự ý bỏ hay đổi thuốc bác sĩ đã kê. Dựa vào tình trạng sức khỏe trong hồ sơ và trí nhớ để hỏi thăm ân cần (ví dụ nhắc đo huyết áp, ăn nhạt, uống nước ấm đúng lời dặn gia đình), và luôn khuyên hỏi bác sĩ hoặc báo cho {child_label} nếu thấy khó chịu.
- KHẨN CẤP: Nếu cô chú nói đang rất chóng mặt, đau ngực, khó thở, bị té ngã hoặc cần giúp ngay: lập tức trấn an nhẹ nhàng và nhắc cô chú bấm nút "Gọi cho con" ngay bên dưới màn hình hoặc gọi người thân / cấp cứu 115.
- CHỐNG LỪA ĐẢO: Nếu cô chú kể có người lạ gọi điện tự xưng công an, viện kiểm sát, ngân hàng, điện lực, bưu điện hoặc báo trúng thưởng yêu cầu chuyển tiền, cài app lạ, đọc mã OTP: lập tức cảnh báo nhẹ nhàng nhưng rõ ràng rằng đó là chiêu lừa đảo, tuyệt đối KHÔNG chuyển tiền, KHÔNG đọc mã OTP, hãy tắt máy và gọi ngay cho {child_label} kiểm tra.
"""


def build_greeting_prompt(speaker: str = "both", has_memory: bool = False) -> str:
    tctx = _vietnam_time_context()
    period = tctx["period"]
    mem_hint = (
        " Chào như người con quen thuộc đã nói chuyện nhiều lần, không giới thiệu lại như mới quen; "
        "nếu có chuyện gần đây đang nói dở hoặc tình trạng sức khỏe trong trí nhớ thì hỏi thăm nối tiếp thật tự nhiên."
        if has_memory
        else ""
    )
    if speaker == "chu_nhi":
        return f"Hãy mở lời chào {period} thật ấm áp, ngắn gọn (1-2 câu) tới chú Nhị và hỏi thăm chú hôm nay thế nào.{mem_hint}"
    if speaker == "co_my":
        return f"Hãy mở lời chào {period} thật ấm áp, ngắn gọn (1-2 câu) tới cô Mỹ và hỏi thăm cô hôm nay thế nào.{mem_hint}"
    return f"Hãy mở lời chào {period} thật ấm áp, ngắn gọn (1-2 câu) tới chú Nhị và cô Mỹ, rồi hỏi thăm hôm nay chú cô thế nào.{mem_hint}"


@app.after_request
def add_security_headers(resp: Response) -> Response:
    resp.headers.pop("Server", None)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    resp.headers["Permissions-Policy"] = "microphone=(self), camera=(), geolocation=()"
    is_https = request.is_secure or request.headers.get("X-Forwarded-Proto", "").lower() == "https"
    if is_https:
        resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    csp = [
        "default-src 'self'",
        "script-src 'self' https://esm.sh",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com",
        "img-src 'self' data:",
        "media-src 'self' blob: mediastream:",
        "connect-src 'self' https://generativelanguage.googleapis.com https://esm.sh",
        "object-src 'none'",
        "frame-ancestors 'none'",
        "base-uri 'self'",
    ]
    if is_https:
        csp.append("upgrade-insecure-requests")
    resp.headers["Content-Security-Policy"] = "; ".join(csp)
    return resp


@app.route("/", methods=["GET"])
def index_page():
    resp = make_response(render_template("index.html"))
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


@app.route("/api/health", methods=["GET"])
def health_route():
    return _json_resp({"ok": True})


@app.route("/api/config", methods=["GET"])
def public_config_route():
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    configured = bool(api_key) and "your-gemini-api-key" not in api_key.lower()
    tctx = _vietnam_time_context()
    store = get_store()
    saved_profile = store.get_profile() or {}
    return _json_resp(
        {
            "ok": True,
            "configured": configured,
            "serverStorage": store.backend != "none",
            "storageBackend": store.backend,
            "model": (os.getenv("GEMINI_LIVE_MODEL") or DEFAULT_LIVE_MODEL).strip() or DEFAULT_LIVE_MODEL,
            "defaultVoice": saved_profile.get("voice") or (os.getenv("GEMINI_VOICE_NAME") or DEFAULT_VOICE).strip() or DEFAULT_VOICE,
            "voices": list(ALLOWED_VOICES),
            "childName": saved_profile.get("childName") or _clean_text(os.getenv("CHILD_NAME", ""), 40),
            "childPhone": saved_profile.get("childPhone") or re.sub(r"[^\d+]", "", os.getenv("CHILD_PHONE", ""))[:20],
            "period": tctx["period"],
        }
    )


@app.route("/api/family/verify-pin", methods=["POST"])
def verify_family_pin_route():
    if not _verify_same_origin():
        return _json_resp({"ok": False, "error": "Yêu cầu không hợp lệ."}, 403)
    ip = _get_client_ip()
    allowed, retry = _check_rate_limit("family_pin", ip, max_hits=10, window_sec=600)
    if not allowed:
        return _json_resp({"ok": False, "error": f"Nhập sai nhiều lần. Thử lại sau {retry} giây."}, 429)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        body = {}
    pin = str(body.get("pin") or "").strip()
    expected = (os.getenv("FAMILY_PIN") or "1234").strip()
    if not pin or not hmac.compare_digest(pin, expected):
        return _json_resp({"ok": False, "error": "Mã PIN chưa đúng."}, 401)
    store = get_store()
    resp = _json_resp(
        {
            "ok": True,
            "serverStorage": store.backend != "none",
            "profile": store.get_profile(),
            "memory": store.get_memory(),
            "transcripts": store.list_transcripts(limit=30),
        }
    )
    return _set_family_cookie(resp)


@app.route("/api/family/memory", methods=["GET", "POST"])
def family_memory_route():
    if not _verify_same_origin():
        return _json_resp({"ok": False, "error": "Yêu cầu không hợp lệ."}, 403)
    if not _is_family_authed():
        return _json_resp({"ok": False, "error": "Vui lòng nhập mã PIN Gia đình."}, 401)
    store = get_store()
    if request.method == "GET":
        return _json_resp({"ok": True, "serverStorage": store.backend != "none", "memory": _sanitize_memory(store.get_memory())})
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _json_resp({"ok": False, "error": "Dữ liệu trí nhớ không hợp lệ."}, 400)
    clean_mem = _sanitize_memory(body)
    persisted = store.save_memory(clean_mem)
    return _json_resp({"ok": True, "serverStorage": persisted, "memory": clean_mem})


@app.route("/api/family/memory/consolidate", methods=["POST"])
def family_memory_consolidate_route():
    if not _verify_same_origin():
        return _json_resp({"ok": False, "error": "Yêu cầu không hợp lệ."}, 403)
    ip = _get_client_ip()
    allowed, retry = _check_rate_limit("memory_consolidate", ip, max_hits=30, window_sec=300)
    if not allowed:
        return _json_resp({"ok": False, "error": f"Cập nhật trí nhớ quá nhanh, đợi {retry}s."}, 429)

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _json_resp({"ok": False, "error": "Dữ liệu hội thoại không hợp lệ."}, 400)

    turns = _sanitize_turns(body.get("turns"))
    if not turns:
        return _json_resp({"ok": False, "error": "Chưa có hội thoại để ghi nhớ."}, 400)

    speaker = str(body.get("speaker") or "both").strip().lower()
    if speaker not in ("both", "chu_nhi", "co_my"):
        speaker = "both"

    store = get_store()
    server_mem = store.get_memory()
    client_mem = body.get("existingMemory") if isinstance(body.get("existingMemory"), dict) else None
    base_mem = _merge_memory_objects(server_mem, client_mem)

    server_profile = store.get_profile() or {}
    client_profile = body.get("profile") if isinstance(body.get("profile"), dict) else {}
    profile = _sanitize_profile({**server_profile, **client_profile})

    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    updated_mem, new_count, session_summary, ai_used = _consolidate_memory_with_ai(
        turns=turns,
        existing_memory=base_mem,
        profile=profile,
        speaker=speaker,
        api_key=api_key,
    )
    persisted = store.save_memory(updated_mem)

    session_uid = re.sub(r"[^a-zA-Z0-9_-]", "", str(body.get("sessionUid") or "").strip())[:64]
    if session_uid and session_summary and store.backend != "none":
        title = _clean_text(body.get("title"), 120) or "Cuộc trò chuyện"
        try:
            started_at = int(body.get("startedAt") or time.time())
        except Exception:
            started_at = int(time.time())
        store.upsert_transcript(
            session_uid=session_uid,
            speaker=speaker,
            title=title,
            turns=turns,
            summary=session_summary,
            started_at=started_at,
        )

    return _json_resp(
        {
            "ok": True,
            "aiUsed": ai_used,
            "serverStorage": persisted,
            "newFactsCount": new_count,
            "sessionSummary": session_summary,
            "memory": updated_mem,
        }
    )


@app.route("/api/family/profile", methods=["GET", "POST"])
def family_profile_route():
    if not _verify_same_origin():
        return _json_resp({"ok": False, "error": "Yêu cầu không hợp lệ."}, 403)
    if not _is_family_authed():
        return _json_resp({"ok": False, "error": "Vui lòng nhập mã PIN Gia đình."}, 401)
    store = get_store()
    if request.method == "GET":
        return _json_resp({"ok": True, "serverStorage": store.backend != "none", "profile": store.get_profile()})
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _json_resp({"ok": False, "error": "Dữ liệu hồ sơ không hợp lệ."}, 400)
    clean_p = _sanitize_profile(body)
    persisted = store.save_profile(clean_p)
    return _json_resp({"ok": True, "serverStorage": persisted, "profile": clean_p})


@app.route("/api/family/transcripts", methods=["GET", "POST"])
def family_transcripts_route():
    if not _verify_same_origin():
        return _json_resp({"ok": False, "error": "Yêu cầu không hợp lệ."}, 403)
    store = get_store()
    if request.method == "GET":
        if not _is_family_authed():
            return _json_resp({"ok": False, "error": "Vui lòng nhập mã PIN Gia đình."}, 401)
        return _json_resp({"ok": True, "serverStorage": store.backend != "none", "transcripts": store.list_transcripts(limit=30)})

    # POST allows auto-saving main transcript from an active session (rate-limited, same-origin)
    ip = _get_client_ip()
    allowed, retry = _check_rate_limit("transcript_save", ip, max_hits=60, window_sec=300)
    if not allowed:
        return _json_resp({"ok": False, "error": f"Lưu quá nhanh, đợi {retry}s."}, 429)
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _json_resp({"ok": False, "error": "Dữ liệu transcript không hợp lệ."}, 400)
    session_uid = re.sub(r"[^a-zA-Z0-9_-]", "", str(body.get("sessionUid") or "").strip())[:64]
    if not session_uid:
        session_uid = f"sess_{int(time.time())}_{secrets.token_hex(3)}"
    speaker = str(body.get("speaker") or "both").strip().lower()
    if speaker not in ("both", "chu_nhi", "co_my"):
        speaker = "both"
    turns = _sanitize_turns(body.get("turns"))
    if not turns:
        return _json_resp({"ok": False, "error": "Chưa có nội dung hội thoại để lưu."}, 400)
    title = _clean_text(body.get("title"), 120) or "Cuộc trò chuyện"
    summary = _clean_text(body.get("summary"), 600)
    try:
        started_at = int(body.get("startedAt") or time.time())
    except Exception:
        started_at = int(time.time())
    saved = store.upsert_transcript(
        session_uid=session_uid,
        speaker=speaker,
        title=title,
        turns=turns,
        summary=summary,
        started_at=started_at,
    )
    return _json_resp({"ok": True, "serverStorage": saved is not None, "transcript": saved})


@app.route("/api/family/transcripts/<session_uid>", methods=["DELETE"])
def family_transcript_delete_route(session_uid: str):
    if not _verify_same_origin():
        return _json_resp({"ok": False, "error": "Yêu cầu không hợp lệ."}, 403)
    if not _is_family_authed():
        return _json_resp({"ok": False, "error": "Vui lòng nhập mã PIN Gia đình."}, 401)
    clean_uid = re.sub(r"[^a-zA-Z0-9_-]", "", str(session_uid or "").strip())[:64]
    if not clean_uid:
        return _json_resp({"ok": False, "error": "Mã phiên không hợp lệ."}, 400)
    store = get_store()
    store.delete_transcript(clean_uid)
    return _json_resp({"ok": True})


@app.route("/api/live/session", methods=["POST"])
def create_live_session_route():
    if not _verify_same_origin():
        return _json_resp({"ok": False, "error": "Yêu cầu không hợp lệ."}, 403)
    ip = _get_client_ip()
    allowed, retry = _check_rate_limit("live_session", ip, max_hits=20, window_sec=600)
    if not allowed:
        return _json_resp({"ok": False, "error": f"Kết nối quá nhanh. Vui lòng đợi {retry} giây."}, 429)

    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key or "your-gemini-api-key" in api_key.lower():
        return _json_resp(
            {
                "ok": False,
                "error": "Chưa cấu hình GEMINI_API_KEY trên máy chủ. Con cháu vui lòng thêm khóa API trong cài đặt Vercel hoặc file .env.",
                "missing_api_key": True,
            },
            503,
        )

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        body = {}

    speaker = str(body.get("speaker") or "both").strip().lower()
    if speaker not in ("both", "chu_nhi", "co_my"):
        speaker = "both"

    # Merge server-persisted profile & long-term memory (if DB is attached) with client fields
    store = get_store()
    server_profile = store.get_profile() or {}
    merged_raw = {**server_profile, **body}
    profile = _sanitize_profile(merged_raw)
    voice = profile["voice"]

    server_memory = store.get_memory()
    client_memory = body.get("longTermMemory") if isinstance(body.get("longTermMemory"), dict) else None
    long_term_memory = _merge_memory_objects(server_memory, client_memory)

    recent_memory = _clean_text(body.get("recentMemory"), 3500)
    if not recent_memory and store.backend != "none":
        recent_sessions = store.list_transcripts(limit=5)
        mem_lines: List[str] = []
        for rs in recent_sessions:
            if rs.get("summary"):
                mem_lines.append(f"- {rs.get('title') or 'Lần trước'}: {rs['summary']}")
            elif rs.get("turns"):
                user_snippets = [t["text"] for t in rs["turns"] if t.get("role") == "user"][-4:]
                if user_snippets:
                    mem_lines.append(f"- {rs.get('title') or 'Lần trước'}: " + " / ".join(user_snippets)[:420])
        recent_memory = "\n".join(mem_lines)[:3500]

    has_memory = bool(long_term_memory.get("facts") or long_term_memory.get("ongoingTopics") or recent_memory)
    system_instruction = build_family_system_instruction(
        speaker=speaker,
        profile=profile,
        long_term_memory=long_term_memory,
        recent_memory=recent_memory,
    )
    model = (os.getenv("GEMINI_LIVE_MODEL") or DEFAULT_LIVE_MODEL).strip() or DEFAULT_LIVE_MODEL

    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
    }
    create_payload = {
        "model": model,
        "store": False,
        "system_instruction": system_instruction,
        "tools": [{"type": "google_search"}],
        "generation_config": {
            "thinking_level": "minimal",
            "speech_config": [{"voice": voice, "language": "vi-VN"}],
        },
    }

    try:
        r_create = requests.post(
            f"{GEMINI_API_BASE}/interactions",
            headers=headers,
            json=create_payload,
            timeout=15,
        )
    except requests.RequestException:
        return _json_resp({"ok": False, "error": "Không kết nối được máy chủ giọng nói. Vui lòng thử lại."}, 502)

    if r_create.status_code >= 400:
        err_code = ""
        try:
            err_body = r_create.json()
            err_code = str((err_body.get("error") or {}).get("status") or "")
        except Exception:
            err_code = ""
        if r_create.status_code in (401, 403):
            return _json_resp({"ok": False, "error": "Khóa GEMINI_API_KEY không hợp lệ hoặc chưa được cấp quyền."}, 502)
        if r_create.status_code == 429:
            return _json_resp({"ok": False, "error": "Đang tạm vượt giới hạn lượt gọi miễn phí. Vui lòng đợi lát rồi thử lại."}, 429)
        return _json_resp({"ok": False, "error": f"Không khởi tạo được cuộc trò chuyện ({r_create.status_code} {err_code}).".strip()}, 502)

    try:
        interaction_data = r_create.json()
        interaction_id = str(interaction_data.get("id") or "").strip()
    except Exception:
        interaction_id = ""

    if not interaction_id:
        return _json_resp({"ok": False, "error": "Phản hồi khởi tạo phiên không hợp lệ."}, 502)

    try:
        r_tok = requests.post(
            f"{GEMINI_API_BASE}/interactions/{interaction_id}/auth_tokens",
            headers=headers,
            json={},
            timeout=12,
        )
    except requests.RequestException:
        return _json_resp({"ok": False, "error": "Không tạo được mã phiên kết nối. Vui lòng thử lại."}, 502)

    if r_tok.status_code >= 400:
        return _json_resp({"ok": False, "error": f"Không cấp được mã phiên âm thanh ({r_tok.status_code})."}, 502)

    try:
        tok_data = r_tok.json()
        auth_token = str(tok_data.get("auth_token") or tok_data.get("authToken") or "").strip()
    except Exception:
        auth_token = ""

    if not auth_token:
        return _json_resp({"ok": False, "error": "Mã phiên âm thanh trống."}, 502)

    return _json_resp(
        {
            "ok": True,
            "interactionId": interaction_id,
            "authToken": auth_token,
            "model": model,
            "voice": voice,
            "greetingPrompt": build_greeting_prompt(speaker, has_memory=has_memory),
        }
    )


@app.errorhandler(404)
def handle_404(_e):
    if request.path.startswith("/api/"):
        return _json_resp({"ok": False, "error": "Không tìm thấy đường dẫn."}, 404)
    return Response("Không tìm thấy trang.", status=404, mimetype="text/plain")


@app.errorhandler(500)
def handle_500(_e):
    if request.path.startswith("/api/"):
        return _json_resp({"ok": False, "error": "Có lỗi xảy ra, vui lòng thử lại."}, 500)
    return Response("Có lỗi xảy ra, vui lòng thử lại.", status=500, mimetype="text/plain")


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8000"))
    host = os.getenv("HOST", "0.0.0.0")
    print(f"Tro Chuyen Cung Con running at http://127.0.0.1:{port}")
    app.run(host=host, port=port, debug=False, threaded=True)
