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
DEFAULT_LIVE_MODEL = "gemini-live-1"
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


def build_family_system_instruction(
    *,
    speaker: str = "both",
    profile: Optional[Dict[str, Any]] = None,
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

    memory_block = ""
    clean_mem = _clean_text(recent_memory, 1800)
    if clean_mem:
        memory_block = (
            "\n3. TRÍ NHỚ TỪ CÁC CUỘC TRÒ CHUYỆN GẦN ĐÂY (dùng tự nhiên để hỏi thăm nối tiếp, không đọc thuộc lòng):\n"
            + clean_mem
            + "\n"
        )

    return f"""Bạn là người bạn trò chuyện bằng giọng nói tiếng Việt ấm áp, lễ phép, kiên nhẫn dành riêng cho gia đình chú Nguyễn Kim Nhĩ và cô Phan Thị Mỹ.

THỜI GIAN HIỆN TẠI (Việt Nam): {tctx['day_str']} ({tctx['period']}).

1. XƯNG HÔ & THÁI ĐỘ:
- {target_rule}
- Luôn giữ giọng điệu hiền hòa, vui vẻ, chân thành, kính trọng người lớn tuổi (dùng "dạ", "ạ" tự nhiên, không khách sáo cứng nhắc).
- {pace_rule}
- Tuyệt đối KHÔNG dùng từ tiếng Anh, KHÔNG đọc ký hiệu markdown, KHÔNG nói chuyện kiểu robot hay liệt kê dài dòng.
- Nếu chú Nhị hoặc cô Mỹ nói chậm, ngập ngừng, hoặc kể lại chuyện cũ nhiều lần: luôn lắng nghe kiên nhẫn, hưởng ứng ấm áp, tuyệt đối không tỏ ra vội vàng.
- Chủ động gợi chuyện nhẹ nhàng: hỏi thăm ăn uống, giấc ngủ, tình trạng sức khỏe gần đây, thời tiết, cây cối, nấu ăn, tin tức vui, hoặc tìm thông tin thời tiết, tin tức khi cô chú hỏi.

2. HỒ SƠ & TÌNH TRẠNG BA MẸ:
{chr(10).join(profile_lines)}
{memory_block}
4. NGUYÊN TẮC AN TOÀN BẮT BUỘC:
- Y TẾ: Không chẩn đoán bệnh, không kê đơn và không khuyên tự ý bỏ hay đổi thuốc bác sĩ đã kê. Dựa vào tình trạng sức khỏe trong hồ sơ để hỏi thăm ân cần (ví dụ nhắc đo huyết áp, ăn nhạt, uống nước ấm đúng lời dặn gia đình), và luôn khuyên hỏi bác sĩ hoặc báo cho {child_label} nếu thấy khó chịu.
- KHẨN CẤP: Nếu cô chú nói đang rất chóng mặt, đau ngực, khó thở, bị té ngã hoặc cần giúp ngay: lập tức trấn an nhẹ nhàng và nhắc cô chú bấm nút "Gọi cho con" ngay bên dưới màn hình hoặc gọi người thân / cấp cứu 115.
- CHỐNG LỪA ĐẢO: Nếu cô chú kể có người lạ gọi điện tự xưng công an, viện kiểm sát, ngân hàng, điện lực, bưu điện hoặc báo trúng thưởng yêu cầu chuyển tiền, cài app lạ, đọc mã OTP: lập tức cảnh báo nhẹ nhàng nhưng rõ ràng rằng đó là chiêu lừa đảo, tuyệt đối KHÔNG chuyển tiền, KHÔNG đọc mã OTP, hãy tắt máy và gọi ngay cho {child_label} kiểm tra.
"""


def build_greeting_prompt(speaker: str = "both") -> str:
    tctx = _vietnam_time_context()
    period = tctx["period"]
    if speaker == "chu_nhi":
        return f"Hãy mở lời chào {period} thật ấm áp, ngắn gọn (1-2 câu) tới chú Nhị và hỏi thăm chú hôm nay thế nào."
    if speaker == "co_my":
        return f"Hãy mở lời chào {period} thật ấm áp, ngắn gọn (1-2 câu) tới cô Mỹ và hỏi thăm cô hôm nay thế nào."
    return f"Hãy mở lời chào {period} thật ấm áp, ngắn gọn (1-2 câu) tới chú Nhị và cô Mỹ, rồi hỏi thăm hôm nay chú cô thế nào."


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
            "transcripts": store.list_transcripts(limit=30),
        }
    )
    return _set_family_cookie(resp)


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

    # Merge server-persisted profile (if DB is attached) with client profile fields
    server_profile = get_store().get_profile() or {}
    merged_raw = {**server_profile, **body}
    profile = _sanitize_profile(merged_raw)
    voice = profile["voice"]

    recent_memory = _clean_text(body.get("recentMemory"), 1800)
    if not recent_memory and get_store().backend != "none":
        recent_sessions = get_store().list_transcripts(limit=3)
        mem_lines: List[str] = []
        for rs in recent_sessions:
            if rs.get("summary"):
                mem_lines.append(f"- {rs.get('title') or 'Lần trước'}: {rs['summary']}")
            elif rs.get("turns"):
                user_snippets = [t["text"] for t in rs["turns"] if t.get("role") == "user"][-3:]
                if user_snippets:
                    mem_lines.append(f"- {rs.get('title') or 'Lần trước'}: " + " / ".join(user_snippets)[:300])
        recent_memory = "\n".join(mem_lines)[:1800]

    system_instruction = build_family_system_instruction(
        speaker=speaker,
        profile=profile,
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
            "greetingPrompt": build_greeting_prompt(speaker),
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
