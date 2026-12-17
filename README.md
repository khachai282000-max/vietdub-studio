# ViệtDub Studio — Web Lồng Tiếng Video Trung → Việt Đa Nhân Vật

Ứng dụng web full-stack chuyên dụng cho việc dịch & lồng tiếng video tiếng Trung sang tiếng Việt (hỗ trợ cả clip ngắn lẫn **phim dài 30–60+ phút**) kèm hệ thống **đăng nhập & Trang Quản trị tài khoản (Admin Panel)**.

## Tính năng nổi bật

1. **Khớp chính xác số lượng nhân vật & phân biệt rõ ♂ Nam / ♀ Nữ / 🧒 Trẻ em:**
   - **Bước 1:** `gemini-3.5-transcribe` bóc tách 100% từng chữ tiếng Trung cùng mốc mili-giây theo sóng âm.
   - **Bước 2:** Gemini đa phương thức xem hình + nghe âm thanh gốc để chốt đúng nhân vật, giới tính, dịch tiếng Việt khớp thời lượng và lọc bỏ lời hát nhạc nền (BGM).
2. **Hỗ trợ video dài 30–60+ phút (Auto-Chunking + Checkpoint):**
   - Video > 5 phút tự động chia từng khúc **4.5 phút**, giữ **bộ nhớ nhân vật xuyên suốt cả phim** và tự lưu tiến độ từng khúc để tiếp tục ngay nếu rớt mạng.
3. **1 nhân vật = Đúng 1 giọng duy nhất xuyên suốt & không trùng lặp:**
   - Kho **30 giọng Studio của Gemini 3.8 TTS** (16 Nam, 14 Nữ) + **Gemini Voice Design**, kèm **Edge TTS Miễn Phí** (Nam Minh / Hoài My + định hình EQ/cao độ cục bộ).
   - Bộ trộn **NumPy Streaming + Smart Ducking** hòa trộn 30 phút âm thanh chỉ trong ~1.5 giây.
4. **Kiểm soát đăng nhập & Quản trị người dùng (SQLite):**
   - Tài khoản Admin tạo/duyệt/khóa/mở khóa/đặt lại mật khẩu/xóa tài khoản và đặt giới hạn số dự án.
   - Tách riêng dữ liệu video theo từng người dùng (thành viên không xem được video của nhau).
   - Khách tự đăng ký sẽ ở trạng thái **Chờ duyệt** cho tới khi Admin kích hoạt.

---

## 1. Chạy trên máy Windows

1. Nhấp đúp file `run.bat` (hoặc chạy `.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000`).
2. Mở trình duyệt tại **http://127.0.0.1:8000**.
3. Đăng nhập tài khoản Admin mặc định lần đầu:
   - **Username:** `admin`
   - **Password:** `admin123` *(bấm nút **Đổi mật khẩu ngay** trên giao diện sau khi đăng nhập)*.

---

## 2. Đưa lên GitHub & Chạy Online Miễn Phí (Hugging Face Spaces / Railway / Render)

Dự án đã có sẵn `.gitignore`, `.dockerignore` và `Dockerfile`.

### Bước 1 — Đẩy mã nguồn lên GitHub
```bash
git init
git add .
git commit -m "Initial VietDub Studio"
git branch -M main
git remote add origin https://github.com/<ten-github-cua-ban>/<ten-repo>.git
git push -u origin main
```
*(File `.gitignore` đã tự chặn `.env`, `.venv/`, `projects/` và `data/` nên không lộ API key hay video cá nhân.)*

### Bước 2 — Chạy Online miễn phí với Hugging Face Spaces (16GB RAM miễn phí)
1. Vào https://huggingface.co/spaces → bấm **Create new Space**.
2. Chọn SDK là **Docker** (chọn **Blank**), quyền **Public** hoặc **Private**.
3. Upload các file dự án (hoặc kết nối đồng bộ từ GitHub repo của bạn).
4. Vào mục **Settings → Variables and secrets** của Space và thêm:
   - `ADMIN_USERNAME` = tên admin bạn muốn (vd: `admin`)
   - `ADMIN_PASSWORD` = mật khẩu mạnh của riêng bạn
   - `GEMINI_API_KEY` *(tùy chọn — nếu muốn cài sẵn cho cả web, hoặc để trống để người dùng tự nhập key của họ)*
5. Đợi ~2–3 phút build xong là bạn có link `https://<ten-ban>-<ten-space>.hf.space` dùng online mọi lúc mọi nơi!

*(Nếu deploy trên **Render.com** hoặc **Railway.app**, chỉ cần kết nối thẳng repo GitHub và chọn chế độ **Docker** — `Dockerfile` tự nhận biến cổng `$PORT`.)*
