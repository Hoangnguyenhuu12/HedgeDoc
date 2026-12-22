# HedgeDoc — Modular Document AI Application

Phân hệ ứng dụng tích hợp (Application Integration Layer) kết nối 3 khối trí tuệ nhân tạo tài liệu độc lập:
1. **Document Quality Gate**: Đo lường vật lý độ mờ, độ tương phản, độ phân giải, bóng đổ và ra quyết định phân luồng.
2. **Document OCR Engine**: Trích xuất cấu trúc văn bản kỹ thuật số nguyên bản và OCR hình ảnh qua mô hình thị giác ngôn ngữ.
3. **Document RAG Engine**: Phân đoạn nhận biết cấu trúc cha con, tìm kiếm lai (véc-tơ + từ khóa + RRF) và sinh câu trả lời có trích dẫn trang.

---

## 1. Cấu trúc thư mục

```text
HedgeDoc/
├── frontend/                      # Mã nguồn giao diện: React, TypeScript, Tailwind, shadcn/ui, assistant-ui
├── web/                           # Giao diện đã build từ frontend/ (không sửa trực tiếp)
├── server/
│   ├── main.py                    # Máy chủ FastAPI: phục vụ web/ và API
│   └── accounts.py                # Tài khoản, phiên đăng nhập, giới hạn sử dụng
├── agents/                        # Hiểu câu hỏi, chọn cách trả lời
├── services/
│   ├── __init__.py
│   ├── engine_loader.py           # Nạp mô-đun độc lập trong không gian tên biệt lập
│   ├── quality_gate_client.py     # Bộ điều hợp kết nối Quality Gate
│   ├── ocr_client.py              # Bộ điều hợp kết nối OCR Engine
│   └── rag_client.py              # Bộ điều hợp kết nối RAG Engine
├── workflows/
│   ├── __init__.py
│   └── document_pipeline.py       # Bộ điều phối luồng tích hợp hoàn chỉnh
├── configs/
│   └── app_config.py              # Nạp biến môi trường và thiết lập cấu hình
├── tests/
│   ├── __init__.py
│   ├── test_services.py           # Kiểm thử tự động 3 bộ điều hợp dịch vụ
│   ├── test_agents.py             # Kiểm thử hiểu câu hỏi và điều phối
│   ├── test_server.py             # Kiểm thử API
│   ├── test_access.py             # Kiểm thử đăng nhập, tách dữ liệu và chống xâm nhập
│   └── test_orchestrator.py       # Kiểm thử tự động toàn bộ luồng tích hợp
├── run_app.py                     # Bật Ollama (nếu chưa chạy), bật máy chủ, mở trình duyệt
├── Mo HedgeDoc.bat                # Bấm đúp để chạy trên Windows
├── manage_accounts.py             # Thêm, khóa tài khoản, đặt lại mật khẩu
├── Quan ly tai khoan.bat          # Bấm đúp để quản lý tài khoản
└── README.md
```

---

## 2. Quy trình xử lý tài liệu (Pipeline Workflow)

```text
[Tệp tải lên]
      │
      ▼
1. Document Quality Gate (Đo độ mờ, tương phản, DPI, bóng đổ)
      │
      ├──> [Bị từ chối] ──> Thông báo lý do & dừng quy trình
      │
      └──> [Đủ điều kiện / Cần tăng cường]
                  │
                  ▼
2. Document OCR Engine (Bóc tách kỹ thuật số hoặc mô hình thị giác ngôn ngữ)
                  │
                  ▼
          [Lược đồ chuẩn OCROutput]
                  │
                  ▼
3. Document RAG Engine (Phân đoạn cấu trúc cha con & lưu véc-tơ)
                  │
                  ▼
4. Giao diện trò chuyện (Tìm kiếm lai & tổng hợp câu trả lời có trích dẫn)
```

---

## 3. Hướng dẫn khởi chạy

### Cài đặt lần đầu
Đặt ba kho `document-quality-gate`, `document-ocr-engine`, `document-rag-engine` cạnh thư mục `HedgeDoc`, rồi:
```bash
cd HedgeDoc
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt -r ../document-quality-gate/requirements.txt -r ../document-ocr-engine/requirements.txt -r ../document-rag-engine/requirements.txt
copy .env.example .env                # rồi chọn mô hình trong .env
```

### Chạy ứng dụng
Trên Windows, bấm đúp **Mo HedgeDoc.bat**. Hoặc:
```bash
python HedgeDoc/run_app.py            # thêm --no-browser hoặc --port 8600 nếu cần
```

Ứng dụng mở tại http://localhost:8501. Máy chủ chỉ nhận kết nối từ chính máy này.

### Cho người khác dùng qua mạng
Mô hình vẫn chạy trên máy này; người khác chỉ cần trình duyệt và tài khoản do bạn cấp.
1. Bấm đúp **Quan ly tai khoan.bat**. Tài khoản đầu tiên là của chủ máy và giữ các tài liệu đang có. Sau đó chọn "Thêm người dùng" cho từng người.
2. Mở đường hầm HTTPS tới máy này. Với [Tailscale](https://tailscale.com/docs/features/tailscale-serve), chỉ người được mời mới vào được địa chỉ:
   ```bash
   tailscale serve 8501
   ```
3. Ghi địa chỉ đó vào `.env` (không có `https://`), rồi mở lại HedgeDoc:
   ```bash
   HEDGEDOC_PUBLIC_HOST=ten-may.ten-mang.ts.net
   ```

Không mở cổng 8501 hoặc cổng 11434 của Ollama trên bộ định tuyến: cả hai không mã hóa đường truyền.

Các lớp bảo vệ:
- Không có trang đăng ký. Mật khẩu lưu dạng băm scrypt, phiên đăng nhập lưu dạng băm SHA-256 và hết hạn sau 7 ngày không dùng.
- Đoán sai 5 lần thì phải đợi 15 phút. Người dùng mới phải đổi mật khẩu tạm.
- Mỗi người có kho tài liệu riêng (`data/users/`), không tìm thấy tài liệu của nhau. Chủ máy vẫn mở được các thư mục này trên ổ đĩa.
- Từ máy khác chỉ nhận HTTPS và đúng địa chỉ trong `HEDGEDOC_PUBLIC_HOST`.
- Giới hạn mỗi ngày cho từng người: `DAILY_QUESTIONS`, `DAILY_UPLOADS`, `USER_STORAGE_MB` trong `.env`.

### Sửa giao diện
Chỉ cần Node.js khi muốn sửa giao diện, không cần khi dùng ứng dụng:
```bash
cd HedgeDoc/frontend
npm install
npm run build                         # ghi kết quả vào web/, sau đó tải lại trang
```

### Chạy kiểm thử tự động
Cần có `.env` trỏ tới mô hình dùng được, vì một số kiểm thử gọi mô hình thật.
```bash
pytest HedgeDoc/tests/ -v
```
