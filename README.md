# Product Video Factory

Dán **một link Shopee** → nhận về một video 9:16 sẵn sàng đăng TikTok / Reels, kèm
caption, hashtag và link affiliate. Mọi thứ chạy local, không lệ thuộc dịch vụ trả phí
(AI script có thể optional dùng Gemini hoặc OpenAI nếu bạn cấu hình).

```
Shopee URL
    │
    ▼  app/shopee.py            ← scrape ảnh + tên + giá + rating + sold
    ▼  app/script.py            ← Gemini / OpenAI / template fallback → hook + body + CTA + caption + hashtag
    ▼  app/tts.py               ← edge-tts (vi-VN) + word-level subtitle cues
    ▼  app/render.py            ← ffmpeg: 1080×1920, Ken Burns, ASS karaoke subtitle, optional BGM
    ▼  app/affiliate.py         ← wrap link Shopee Affiliate / Accesstrade
    │
    └─► MP4 + caption.txt + voice.mp3 + ASS subtitle
```

## Yêu cầu hệ thống

- Python **3.11+**
- `ffmpeg` ≥ 4.4 trong `$PATH`
- ~500 MB cho deps Python (gồm Pillow + google-generativeai + openai)

## Cài đặt

```bash
git clone https://github.com/Chung-png/product-video-factory.git
cd product-video-factory

# Khuyến nghị dùng uv (https://docs.astral.sh/uv/)
uv venv
source .venv/bin/activate
uv pip install -e ".[dev]"

# Hoặc dùng pip:
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env   # rồi điền API key (nếu có)
```

### Cài `ffmpeg` (bắt buộc — đây là phần render video)

- **Windows**:
  ```powershell
  winget install -e --id Gyan.FFmpeg
  ```
  Sau khi cài **đóng PowerShell và mở lại** để PATH được refresh, kiểm tra `ffmpeg -version`.
- **macOS**: `brew install ffmpeg`
- **Ubuntu/Debian**: `sudo apt install -y ffmpeg`

Nếu binary không nằm trong PATH bạn có thể set trực tiếp:

```bash
export FFMPEG_PATH=/đường/dẫn/ffmpeg
export FFPROBE_PATH=/đường/dẫn/ffprobe
```

App sẽ phát hiện ffmpeg/ffprobe khi khởi động và:
- header trang web hiện badge `⚠ Thiếu ffmpeg` nếu chưa có,
- endpoint `GET /api/health` trả `ffmpeg_ready: false` + đường dẫn đã tìm được.

## Chạy

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Mở http://localhost:8000 → dán link Shopee → chọn template → bấm **Tạo video**.

## Cấu hình

Toàn bộ là **optional** — không có API key thì tool vẫn chạy được:

| Biến môi trường              | Mặc định          | Ghi chú                                   |
|------------------------------|-------------------|-------------------------------------------|
| `GEMINI_API_KEY`             | _empty_           | Free tier, ưu tiên cao nhất               |
| `OPENAI_API_KEY`             | _empty_           | Fallback nếu Gemini không có              |
| `SHOPEE_AFFILIATE_SUB_ID`    | _empty_           | Append `?sub_id=...` vào link Shopee     |
| `ACCESSTRADE_PUBLISHER_ID`   | _empty_           | Generate link `gobiz.vn/aff_r?...`        |
| `STORAGE_DIR`                | `./storage`       | Nơi lưu MP4 / audio / subtitle các job    |

## Template video

| ID             | Tone                                  |
|----------------|----------------------------------------|
| `hook_fast`    | Hook giật gân, nhịp nhanh (TikTok)     |
| `review_chill` | Review chân thật, giọng tâm tình        |
| `flash_sale`   | FOMO, sale có hạn, đếm ngược           |
| `compare`      | Liệt kê 3 lý do nên mua                |

## API endpoints

- `POST /api/scrape`   — Body: `{"url": "..."}`
- `POST /api/generate` — Body: xem `GenerateRequest` trong `app/models.py`
- `GET  /api/jobs/{id}` — Poll trạng thái job
- `GET  /api/jobs/{id}/video` — Tải MP4
- `GET  /api/jobs/{id}/caption` — Tải caption.txt
- `GET  /api/templates`, `GET /api/voices`

## Phát triển

```bash
pytest -q
ruff check .
```

## Lưu ý pháp lý

- Tool chỉ scrape **public product page** của Shopee. Bạn chịu trách nhiệm về
  việc tuân thủ ToS của Shopee và bản quyền hình ảnh khi tái sử dụng cho mục
  đích thương mại.
- BGM mặc định **không kèm theo** repo (vấn đề bản quyền). Thả file `.mp3` /
  `.m4a` vào `app/static/bgm/<tag>_*.mp3` (tag = `upbeat` / `lofi` / `energetic`)
  để bật nhạc nền.
