# RailGuard V2 · IOT-Railway

RailGuard V2 chạy trên **ESP8266 NodeMCU + hai MPU6500**, tập trung vào giám sát tình trạng mối nối bằng FFT, EWMA, hiệu chuẩn, TinyML và bảo dưỡng theo tình trạng. Dashboard V2 là trang mặc định, bản V1 truy cập tại `/v1`. Firmware V1 vẫn nằm trong `firmware/Railway_ESP8266/`.

### Chạy RailGuard V2

```powershell
cd web
npm.cmd ci
npm.cmd run build
cd ..\backend
# Chỉ khi muốn trình diễn không có ESP:
$env:ESP_URL='disabled'
python server.py
```

Mở `http://127.0.0.1:8000`, chọn **Demo** trên thanh đầu trang để thử các kịch bản và quy trình bảo dưỡng. Chế độ **Live** đọc ESP qua Wi-Fi. Để sử dụng phần cứng, nạp `firmware/RailGuard_V2/RailGuard_V2.ino` cho NodeMCU 1.0 và kết nối Wi-Fi `Railway-IoT`. Bỏ biến `ESP_URL` trước khi khởi động lại backend.

[Hướng dẫn triển khai V2, logger, huấn luyện, hiệu chuẩn, API và kết quả kiểm thử](docs/RAILGUARD_V2.md).

## Tài liệu V1

[Thuật toán V1, backtesting, log XYZ, kiểm thử và hướng dẫn chọn chế độ](docs/V1_ALGORITHM.md). Firmware V1 tiếp tục nằm trong `firmware/Railway_ESP8266/`; dashboard V1 ở `/v1`.

Ứng dụng giám sát mô hình đường ray gồm giao diện Vue 3, backend Python và firmware ESP8266. Hai cảm biến MPU6500 theo dõi rung của mối nối; màn hình điều phối tuyến là mô phỏng. Đây là mô hình thử nghiệm, không phải thiết bị được chứng nhận an toàn đường sắt.

## Yêu cầu

- Git.
- Node.js 22 LTS (22.12 trở lên) và npm.
- Python 3.10 trở lên.
- Arduino IDE 2.x và ESP8266 Arduino Core nếu triển khai phần cứng.
- Google Maps API key chỉ khi muốn bật bản đồ Google; ứng dụng mặc định dùng sơ đồ ray mô phỏng và không cần key.

## 1. Clone mã nguồn

```bash
git clone https://github.com/QuangHoan3112/IOT-Railway.git
cd IOT-Railway
```

Khi cần lấy phiên bản mới trên máy đã clone:

```bash
git pull origin main
cd web
npm ci
npm run build
```

Trong PowerShell, nếu lệnh `npm` bị chặn bởi execution policy, dùng `npm.cmd` thay cho `npm`.

## 2. Đấu nối cảm biến

Tắt nguồn trước khi đấu hoặc tháo dây. Nối hai MPU6500 song song trên bus I²C:

| Chân MPU6500 | Cảm biến S1 (địa chỉ `0x68`) | Cảm biến S2 (địa chỉ `0x69`) |
|---|---|---|
| VCC | 3V3 | 3V3 |
| GND | GND | GND |
| SDA | D2 | D2 |
| SCL | D1 | D1 |
| AD0/SDO | GND | 3V3 |
| NCS | 3V3 | 3V3 |

Để các chân khác không nối. Gắn motor vào thanh S1 và dùng nguồn riêng đúng định mức; không cấp motor từ GPIO. Cố định cảm biến, cách điện với kim loại và không tháo lắp dây khi mạch đang có điện.

## 3. Nạp firmware ESP8266

1. Mở `firmware/Railway_ESP8266/Railway_ESP8266.ino` bằng Arduino IDE.
2. Cài ESP8266 Arduino Core nếu máy chưa có.
3. Chọn board **NodeMCU 1.0 (ESP-12E Module)** và đúng cổng COM/serial đang kết nối.
4. Upload firmware, rồi mở Serial Monitor ở `115200` baud.
5. Ghi lại mật khẩu được in ở dòng `Wi-Fi password` và kết nối vào Wi-Fi `Railway-IoT`. Mật khẩu được cấu hình trong sketch và in trên Serial Monitor. API cảm biến ở `http://192.168.4.1/api/data`.

Giữ máy chạy backend kết nối vào Wi-Fi `Railway-IoT`. Windows có thể báo mạng này không có Internet; giữ kết nối khi kiểm tra thiết bị. Có thể xác nhận API bằng trình duyệt hoặc:

```bash
curl http://192.168.4.1/api/data
```

## 4. Cài và build giao diện

Từ thư mục gốc dự án:

```bash
cd web
npm ci
npm run build
```

Lệnh build tạo `web/dist/`, là thư mục backend dùng để phục vụ website và PWA. Không cần cài thư viện Python bên ngoài.

## 5. Chạy backend và website

Mở một terminal tại thư mục gốc dự án:

```bash
cd backend
python server.py
```

Trên Windows, nếu `python` không được nhận diện, dùng `py -3 server.py`. Backend mặc định mở tại `http://127.0.0.1:8000`, đọc ESP từ `http://192.168.4.1/api/data` và lưu lịch sử vào `backend/data/railway.db` (tự tạo khi chạy lần đầu).

Chưa cắm ESP thì chạy chế độ demo không cảm biến trong PowerShell:

```powershell
cd backend
$env:ESP_URL = 'disabled'
python server.py
```

Chế độ này bỏ qua collector ESP; `/api/current` báo offline là bình thường, còn đồng hồ tàu và các lỗi phát thủ công vẫn mô phỏng được. Khi cắm ESP, dừng backend bằng `Ctrl+C`, xóa biến bằng `Remove-Item Env:ESP_URL` rồi chạy lại `python server.py`.

Mở `http://127.0.0.1:8000/v1` để dùng ứng dụng V1. Kiểm tra `http://127.0.0.1:8000/api/current`; khi phần cứng và Wi-Fi hoạt động, kết quả cần có `"online": true` và một `sample`.

### Demo điều phối tuyến

Mở mục **Điều phối tuyến** trong giao diện. Demo có 9 ga tham chiếu trên hành lang Hà Nội–Vinh, 2 nút và một đoạn tránh giả lập, cùng 6 mác tàu khách theo ảnh chụp lịch công khai và 2 chuyến minh hoạ. Đồng hồ có thể chạy ở tốc độ 1×, 10×, 30× hoặc 60×; chọn **Đặt lại** để nạp lại kịch bản.

- **Lỗi phía trước · có đường tránh**: phát lỗi tại Bỉm Sơn–Thanh Hóa, xem đề xuất vòng qua đoạn giả lập, rồi chọn áp dụng hoặc từ chối.
- **Lỗi tuyến · không có đường tránh**: kiểm tra phương án chờ tại ga khi đóng đoạn chính; chọn thời lượng **Chưa rõ** để mô phỏng đóng tuyến chưa có giờ khôi phục.
- **Lỗi trên đoạn đang có tàu**: tàu giữ nguyên vị trí trong đoạn bị lỗi; tàu khác không được lập lịch chiếm đoạn đó.
- Bộ phát lỗi hỗ trợ đóng đoạn, lỗi tín hiệu (khóa đoạn) và hạn chế tốc độ. Khi ESP kết nối, bất thường rung/lỗi cảm biến trên mối nối được ánh xạ vào đoạn mô phỏng; cần 5 mẫu `NORMAL` liên tiếp và xác nhận phục hồi mới xoá sự cố ESP.

Giờ tàu là ảnh chụp tĩnh, vị trí tàu được tính bằng đồng hồ mô phỏng; không có feed vị trí tàu trực tiếp. Đường tránh, sức chứa ga, giãn cách và các chuyến địa phương/hàng là giả định demo. **Không kết nối mô phỏng này với tàu, tín hiệu hay thiết bị khóa liên động thật.**

Các endpoint demo: `GET /api/dispatch/state`; `POST /api/dispatch/demo/reset`; `POST /api/dispatch/demo/control`; `POST /api/dispatch/incidents`; `POST /api/dispatch/incidents/{id}/resolve`; `POST /api/dispatch/proposals/{id}/decision`.

Nếu ESP dùng URL khác, đặt biến môi trường trước khi chạy backend:

```powershell
# PowerShell
$env:ESP_URL = 'http://192.168.4.1/api/data'
python server.py
```

```bash
# macOS/Linux
ESP_URL=http://192.168.4.1/api/data python server.py
```

Chạy backend trước khi mở trang. Không chạy nhiều bản backend cùng lúc vì chúng cùng ghi vào database.

### Chế độ phát triển giao diện

Để Vite tự cập nhật giao diện khi sửa mã, giữ backend chạy trong terminal thứ nhất rồi mở terminal thứ hai ở thư mục gốc:

```bash
cd web
npm run dev
```

Mở `http://127.0.0.1:5173`. Vite chuyển tiếp các request `/api` đến backend cổng `8000`. Nếu API điều phối trả `404`, dừng tiến trình backend cũ bằng `Ctrl+C`, mở lại đúng `backend/server.py` trong dự án này và xác nhận terminal in `Dispatch API: enabled`. Sau khi chỉnh giao diện, chạy lại `npm run build` để cập nhật bản được backend phục vụ.

### Cài thử PWA trên Android Emulator

Khi emulator đang mở, chạy trên máy tính:

```bash
adb reverse tcp:8000 tcp:8000
```

Mở Chrome trong emulator tại `http://127.0.0.1:8000`, rồi chọn **Cài ứng dụng**. Cài PWA trên điện thoại thật cần website chạy qua HTTPS; chỉ dùng HTTP trong mạng LAN để xem thử giao diện.

## 6. Tuỳ chọn Google Maps

Ứng dụng mặc định dùng sơ đồ ray mô phỏng, không cần API key. Để bật Google Maps, sao chép `web/.env.example` thành `web/.env.local`, đặt `VITE_GOOGLE_MAPS_API_KEY`, bật Maps JavaScript API trong Google Cloud và giới hạn key theo HTTP referrer. Khởi động lại Vite hoặc build lại sau khi đổi cấu hình. Không commit `.env.local`.

## 7. Kiểm tra và xử lý lỗi

- Backend tự tạo database tại `backend/data/railway.db`. Không xóa file này nếu muốn giữ lịch sử đã thu.
- Chạy kiểm tra backend từ thư mục `backend` bằng `python -m unittest -v test_server test_dispatch` (Windows có thể dùng `py -3 -m unittest -v test_server test_dispatch`).
- Nếu `/api/current` báo `online: false`, kiểm tra Serial Monitor, trạng thái hai cảm biến và máy tính đã kết nối Wi-Fi `Railway-IoT` chưa.
- Nếu trang không mở, xác nhận backend đang chạy và build đã tạo `web/dist/`; kiểm tra cổng `8000` có bị chương trình khác sử dụng không.
- `NO_VIBRATION`, `WARMING_UP`, `NORMAL`, `ABNORMAL`, `SENSOR_ERROR` và `OFFLINE` là các trạng thái khác nhau; mất kết nối không đồng nghĩa với hoạt động bình thường.

ESP lấy mẫu khoảng 200 Hz và phát một cửa sổ khoảng 0,5 giây. Backend polling mỗi 0,2 giây sau mỗi request nên có thể bỏ lỡ một số cửa sổ; `missed_samples` báo số sequence bị bỏ qua trong phiên hiện tại. Các ngưỡng trong firmware là giá trị sơ bộ, cần hiệu chuẩn theo mô hình thực tế và không đảm bảo phân loại đúng trong mọi điều kiện.

## API

| Thành phần | Endpoint | Mô tả |
|---|---|---|
| ESP8266 | `/api/data` | Mẫu cảm biến mới nhất dạng JSON |
| ESP8266 | `/api/health` | Mẫu cảm biến mới nhất |
| Backend | `/api/current` | Trạng thái online và mẫu mới nhất |
| Backend | `/api/dispatch/state` | Đồng hồ mô phỏng, mạng, tàu, đoạn khóa, đề xuất và nhật ký |
| Backend | `/api/dispatch/demo/reset` | Nạp một kịch bản demo |
| Backend | `/api/dispatch/demo/control` | Chạy, tạm dừng, bước một phút hoặc đổi tốc độ |
| Backend | `/api/dispatch/incidents` | Phát lỗi ray/tín hiệu hoặc hạn chế tốc độ trong mô phỏng |
| Backend | `/api/dispatch/incidents/{id}/resolve` | Xác nhận phục hồi sự cố |
| Backend | `/api/dispatch/proposals/{id}/decision` | Áp dụng hoặc từ chối đề xuất mô phỏng |
| Backend | `/api/history` | Tối đa 120 mẫu gần nhất |
| Backend | `/api/events` | Tối đa 100 sự kiện trạng thái gần nhất |
| Backend | `/api/export.csv` | Tải các mẫu đã lưu dưới dạng CSV |
