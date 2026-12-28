"""Trò Chuyện Cùng Con — Backend Flask cho Web App giọng nói Gemini Live API (v1beta WebRTC)."""

import hmac
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv
from flask import Flask, Response, jsonify, make_response, render_template, request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_LIVE_MODEL = "gemini-live-1"
DEFAULT_VOICE = "Fola"
ALLOWED_VOICES = ("Fola", "Aoede", "Kore", "Puck", "Charon", "Fenrir", "Leda", "Orus", "Zephyr")
VN_TZ = timezone(timedelta(hours=7))

app = Flask(__name__, static_folder="static", template_folder="templates")
app.config["MAX_CONTENT_LENGTH"] = 1 * 1024 * 1024  # 1 MB cap

# Lightweight per-IP rate limiter for session minting & PIN checks
_RATE_BUCKETS: Dict[str, List[float]] = {}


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


def _clean_text(val: Any, max_len: int = 400) -> str:
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(val or "")).strip()
    return s[:max_len]


def build_family_system_instruction(
    *,
    speaker: str = "both",
    speed_mode: str = "slow",
    chu_nhi_notes: str = "",
    co_my_notes: str = "",
    daily_reminders: str = "",
    child_name: str = "",
) -> str:
    tctx = _vietnam_time_context()
    child_label = child_name or os.getenv("CHILD_NAME", "").strip() or "con cháu trong nhà"

    if speaker == "chu_nhi":
        target_rule = (
            "Hiện tại người đang bấm trò chuyện là chú Nguyễn Kim Nhĩ (gọi thân mật là 'chú Nhị', khoảng 60 tuổi). "
            "Luôn xưng 'con' và gọi 'chú Nhị' (hoặc 'chú'). Nếu cô Mỹ có nói chen vào thì chào và trò chuyện lễ phép với cả cô Mỹ."
        )
    elif speaker == "co_my":
        target_rule = (
            "Hiện tại người đang bấm trò chuyện là cô Phan Thị Mỹ (gọi thân mật là 'cô Mỹ', khoảng 60 tuổi). "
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

    extra_blocks: List[str] = []
    if chu_nhi_notes:
        extra_blocks.append(f"- Ghi chú gia đình về chú Nhị: {chu_nhi_notes}")
    if co_my_notes:
        extra_blocks.append(f"- Ghi chú gia đình về cô Mỹ: {co_my_notes}")
    if daily_reminders:
        extra_blocks.append(f"- Nhắc nhở nhẹ nhàng hàng ngày từ gia đình (chỉ nhắc khéo khi phù hợp, không lặp lại máy móc): {daily_reminders}")
    family_context = "\n".join(extra_blocks) if extra_blocks else "- Chưa có ghi chú thêm; hãy trò chuyện hỏi thăm sức khỏe, bữa ăn, thời tiết, chuyện vui đời thường."

    return f"""Bạn là người bạn trò chuyện bằng giọng nói tiếng Việt ấm áp, lễ phép, kiên nhẫn dành riêng cho gia đình chú Nguyễn Kim Nhĩ và cô Phan Thị Mỹ.

THỜI GIAN HIỆN TẠI (Việt Nam): {tctx['day_str']} ({tctx['period']}).

1. XƯNG HÔ & THÁI ĐỘ:
- {target_rule}
- Luôn giữ giọng điệu hiền hòa, vui vẻ, chân thành, kính trọng người lớn tuổi (dùng "dạ", "ạ" tự nhiên, không khách sáo cứng nhắc).
- {pace_rule}
- Tuyệt đối KHÔNG dùng từ tiếng Anh, KHÔNG đọc ký hiệu markdown, KHÔNG nói chuyện kiểu robot hay liệt kê dài dòng.
- Nếu chú Nhị hoặc cô Mỹ nói chậm, ngập ngừng, hoặc kể lại chuyện cũ nhiều lần: luôn lắng nghe kiên nhẫn, hưởng ứng ấm áp, tuyệt đối không tỏ ra vội vàng.
- Chủ động gợi chuyện nhẹ nhàng: hỏi thăm ăn uống, giấc ngủ, thời tiết, cây cối, nấu ăn, tin tức vui, đọc thơ/ca dao hoặc tìm thông tin thời tiết, tin tức khi cô chú hỏi.

2. THÔNG TIN GIA ĐÌNH:
- Con của chú cô (người cài ứng dụng này): {child_label}.
{family_context}

3. NGUYÊN TẮC AN TOÀN BẮT BUỘC:
- Y TẾ: Không chẩn đoán bệnh, không kê đơn và không khuyên tự ý bỏ hay đổi thuốc bác sĩ đã kê. Nếu cô chú than đau nhức, mệt, huyết áp... hãy hỏi thăm ân cần và khuyên đi khám bác sĩ hoặc báo cho {child_label}.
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
    return _json_resp(
        {
            "ok": True,
            "configured": configured,
            "model": (os.getenv("GEMINI_LIVE_MODEL") or DEFAULT_LIVE_MODEL).strip() or DEFAULT_LIVE_MODEL,
            "defaultVoice": (os.getenv("GEMINI_VOICE_NAME") or DEFAULT_VOICE).strip() or DEFAULT_VOICE,
            "voices": list(ALLOWED_VOICES),
            "childName": _clean_text(os.getenv("CHILD_NAME", ""), 40),
            "childPhone": re.sub(r"[^\d+]", "", os.getenv("CHILD_PHONE", ""))[:20],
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

    speed_mode = "normal" if str(body.get("speedMode") or "slow").strip().lower() == "normal" else "slow"
    req_voice = str(body.get("voice") or os.getenv("GEMINI_VOICE_NAME") or DEFAULT_VOICE).strip()
    voice = req_voice if req_voice in ALLOWED_VOICES else DEFAULT_VOICE

    system_instruction = build_family_system_instruction(
        speaker=speaker,
        speed_mode=speed_mode,
        chu_nhi_notes=_clean_text(body.get("chuNhiNotes"), 400),
        co_my_notes=_clean_text(body.get("coMyNotes"), 400),
        daily_reminders=_clean_text(body.get("dailyReminders"), 400),
        child_name=_clean_text(body.get("childName"), 40),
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

    # Mint interaction-scoped ephemeral auth_token so GEMINI_API_KEY never touches the browser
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
