# Trò Chuyện Cùng Con — Web App Giọng Nói Cho Chú Nhị & Cô Mỹ

Ứng dụng web PWA tối ưu cho **iOS (iPhone / iPad)**, sử dụng **Gemini Live API (`gemini-live-1` over WebRTC `v1beta`)** giúp **chú Nguyễn Kim Nhĩ (chú Nhị)** và **cô Phan Thị Mỹ (cô Mỹ)** trò chuyện trực tiếp bằng giọng nói tiếng Việt một cách tự nhiên, rảnh tay, chỉ với **1 chạm duy nhất**.

## Tính năng nổi bật
- **1 chạm là trò chuyện rảnh tay:** Bấm nút lớn ở giữa màn hình 1 lần để mở micro trên iOS Safari, sau đó cứ nói chuyện tự nhiên liên tục — không cần bấm giữ nút, hỗ trợ ngắt lời tự nhiên.
- **Tự động mở lời chào thân mật:** Vừa kết nối xong, "Con" tự chào hỏi chú Nhị / cô Mỹ theo buổi sáng – trưa – chiều – tối để chú cô dễ bắt nhịp trò chuyện.
- **Tối ưu riêng cho người ~60 tuổi trên iOS:** Chữ to rõ tương phản cao, màu nền kem dịu mắt, phụ đề trực tiếp cỡ lớn, chống tắt màn hình khi đang nói chuyện (Wake Lock), nút **Gọi cho con** 1 chạm.
- **An toàn & bảo vệ người lớn tuổi:** Không tư vấn bỏ thuốc/chẩn đoán bệnh; tự động cảnh báo lừa đảo (giả danh công an, ngân hàng, hỏi mã OTP); nhắc gọi con cháu khi chú cô thấy mệt.
- **Cài đặt Gia đình (có mã PIN):** Con cháu có thể thêm sở thích, ghi chú, nhắc nhở nhẹ nhàng hàng ngày và số điện thoại liên hệ khẩn cấp ngay trên web (mã PIN mặc định: `1234`).
- **Bảo mật API Key:** `GEMINI_API_KEY` chỉ lưu ở backend; trình duyệt chỉ nhận `auth_token` tạm thời theo từng phiên trò chuyện (`store: false`).

## Chạy cục bộ (Local)
1. Sao chép file cấu hình mẫu:
   ```bash
   cp .env.example .env
   ```
2. Điền `GEMINI_API_KEY` lấy miễn phí từ [Google AI Studio](https://aistudio.google.com/apikey) vào file `.env`.
3. Cài thư viện và chạy:
   ```bash
   pip install -r requirements.txt
   python app.py
   ```
4. Mở trình duyệt tại `http://127.0.0.1:8000` (trên iPhone cần HTTPS — triển khai lên Vercel để dùng micro trực tiếp trên iOS Safari).

## Triển khai lên Vercel (khuyên dùng cho iPhone / iPad)
1. Đưa thư mục `tro-chuyen-gia-dinh` lên một repo GitHub mới.
2. Vào [Vercel](https://vercel.com) → **Add New Project** → chọn repo vừa tạo.
3. Trong **Environment Variables**, thêm:
   - `GEMINI_API_KEY`: khóa Gemini API của bạn
   - `FAMILY_PIN`: mã PIN 4–6 số cho mục cài đặt gia đình (mặc định `1234`)
   - `CHILD_PHONE`: số điện thoại của bạn để hiện nút **Gọi cho con** (tùy chọn)
4. Bấm **Deploy** → mở đường dẫn HTTPS trên Safari của iPhone ba mẹ → bấm nút **Chia sẻ (Share)** → **Thêm vào Màn hình chính (Add to Home Screen)** để thành biểu tượng app 1 chạm!
