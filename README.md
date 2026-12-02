# IOT-Railway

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
5. Ghi lại mật khẩu được in ở dòng `Wi-Fi password` và kết nối vào Wi-Fi `Railway-IoT`. Mật khẩu được tạo ngẫu nhiên sau mỗi lần khởi động ESP; đọc lại trên Serial Monitor nếu khởi động lại thiết bị. API cảm biến ở `http://192.168.4.1/api/data`.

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

Trên Windows, nếu `python` không được nhận diện, dùng `py -3 server.py`. Backend mặc định mở tại `http://127.0.0.1:8000`, đồng thời đọc ESP từ `http://192.168.4.1/api/data` và lưu lịch sử vào `backend/data/railway.db` (tự tạo khi chạy lần đầu).

Mở `http://127.0.0.1:8000` để dùng ứng dụng. Kiểm tra `http://127.0.0.1:8000/api/current`; khi phần cứng và Wi-Fi hoạt động, kết quả cần có `"online": true` và một `sample`.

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

Mở `http://127.0.0.1:5173`. Vite chuyển tiếp các request `/api` đến backend cổng `8000`. Sau khi chỉnh giao diện, chạy lại `npm run build` để cập nhật bản được backend phục vụ.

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
- Chạy kiểm tra backend từ thư mục `backend` bằng `python -m unittest -v test_server` (Windows có thể dùng `py -3 -m unittest -v test_server`).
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
| Backend | `/api/history` | Tối đa 120 mẫu gần nhất |
| Backend | `/api/events` | Tối đa 100 sự kiện trạng thái gần nhất |
| Backend | `/api/export.csv` | Tải các mẫu đã lưu dưới dạng CSV |
