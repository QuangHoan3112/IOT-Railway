# Railway IoT V1

Ứng dụng giám sát mô hình đường ray với firmware ESP8266 NodeMCU, hai cảm biến MPU6500, backend Python và dashboard Vue/PWA. Giao diện có ba màn hình: giám sát kỹ thuật, giám sát an toàn và điều phối tuyến mô phỏng. Thuật toán mặc định là Sliding V1. Đây là mô hình thử nghiệm, không phải thiết bị được chứng nhận an toàn đường sắt.

Firmware V1 nằm tại firmware/Railway_ESP8266/. [Tài liệu thuật toán, các chế độ và kết quả kiểm tra](docs/V1_ALGORITHM.md).

## Yêu cầu

- Node.js 22 LTS (22.12 trở lên) và npm.
- Python 3.10 trở lên.
- Arduino IDE 2.x và ESP8266 Arduino Core nếu dùng phần cứng.
- Google Maps API key chỉ khi muốn bật bản đồ Google. Sơ đồ ray mô phỏng hoạt động mặc định, không cần key.

## Build giao diện

Từ thư mục gốc dự án:

~~~powershell
cd web
npm.cmd ci
npm.cmd run build
~~~

Build tạo web/dist/; backend dùng thư mục này để phục vụ giao diện và PWA.

## Đấu nối cảm biến

Tắt nguồn trước khi đấu hoặc tháo dây. Nối hai MPU6500 song song trên bus I²C:

| Chân MPU6500 | Cảm biến S1 (0x68) | Cảm biến S2 (0x69) |
|---|---|---|
| VCC | 3V3 | 3V3 |
| GND | GND | GND |
| SDA | D2 | D2 |
| SCL | D1 | D1 |
| AD0/SDO | GND | 3V3 |
| NCS | 3V3 | 3V3 |

Để các chân khác không nối. Gắn motor vào thanh S1 và dùng nguồn riêng đúng định mức; không cấp motor từ GPIO. Cố định cảm biến, cách điện với kim loại và không tháo lắp dây khi mạch đang có điện.

## Nạp firmware

1. Mở firmware/Railway_ESP8266/Railway_ESP8266.ino bằng Arduino IDE.
2. Cài ESP8266 Arduino Core nếu máy chưa có.
3. Chọn board **NodeMCU 1.0 (ESP-12E Module)** và đúng cổng COM.
4. Upload firmware, rồi mở Serial Monitor ở 115200 baud.
5. Kết nối máy tính với Wi-Fi Railway-IoT; mật khẩu được cấu hình trong sketch và in trên Serial Monitor. API cảm biến ở http://192.168.4.1/api/data.

Giữ máy tính chạy backend kết nối với Wi-Fi Railway-IoT. Windows có thể báo mạng không có Internet; giữ kết nối khi kiểm tra thiết bị. Xác nhận API bằng trình duyệt hoặc:

~~~powershell
curl.exe http://192.168.4.1/api/data
~~~

## Chạy backend và website

Build giao diện trước, sau đó mở terminal tại thư mục backend:

~~~powershell
cd backend
python server.py
~~~

Nếu lệnh python không được nhận diện, dùng py -3 server.py. Backend mặc định mở tại http://127.0.0.1:8000, đọc ESP từ http://192.168.4.1/api/data và lưu lịch sử tại backend/data/railway.db.

Chưa kết nối ESP thì có thể mở dashboard ở trạng thái offline bằng:

~~~powershell
$env:ESP_URL = 'disabled'
python server.py
~~~

Chế độ này không tạo số đo cảm biến. Màn hình điều phối tuyến vẫn chạy mô phỏng độc lập trong trình duyệt và không gửi lệnh tới tàu thật.

Mở http://127.0.0.1:8000. Khi phần cứng và Wi-Fi hoạt động, http://127.0.0.1:8000/api/current cần trả "online": true cùng một sample. Không chạy nhiều backend cùng lúc vì chúng cùng ghi vào database.

Nếu ESP dùng URL khác, đặt biến môi trường trước khi chạy server:

~~~powershell
$env:ESP_URL = 'http://192.168.4.1/api/data'
python server.py
~~~

### Chạy giao diện phát triển

Giữ backend chạy ở terminal thứ nhất, rồi mở terminal thứ hai:

~~~powershell
cd web
npm.cmd run dev
~~~

Mở http://127.0.0.1:5173. Vite chuyển tiếp /api tới backend cổng 8000. Chế độ PWA cài đặt nên được kiểm tra bằng bản build ở cổng 8000.

### Cài PWA trên Android Emulator

Mở Pixel emulator trong Android Studio. Trong PowerShell trên máy tính, chạy:

~~~powershell
$adbPath = Join-Path $env:LOCALAPPDATA 'Android\Sdk\platform-tools\adb.exe'
& $adbPath devices -l
& $adbPath reverse tcp:8000 tcp:8000
~~~

Mở Chrome trong emulator tại http://localhost:8000, rồi chọn **Cài ứng dụng** hoặc mở menu Chrome và chọn cài đặt ứng dụng. Điện thoại thật cần website qua HTTPS để cài PWA.

## Google Maps (tuỳ chọn)

Ứng dụng mặc định dùng sơ đồ ray mô phỏng. Để bật Google Maps, sao chép web/.env.example thành web/.env.local, đặt VITE_GOOGLE_MAPS_API_KEY, bật Maps JavaScript API và giới hạn key theo HTTP referrer. Khởi động lại Vite hoặc build lại sau khi đổi cấu hình. Không commit web/.env.local.

## Kiểm tra

~~~powershell
cd backend
python -m unittest -v test_server
cd ..
python tests/test_v1_analysis.py
g++ -std=c++11 -O2 -Wall -Wextra tests/v1_algorithm_test.cpp -o v1_algorithm_test.exe
.\v1_algorithm_test.exe
cd web
npm.cmd run build
~~~

ESP lấy mẫu khoảng 200 Hz và phát cửa sổ khoảng 0,5 giây. Collector V1 polling mỗi 80 ms; missed_samples đếm sequence bị bỏ qua giữa các mẫu backend nhận được. Các ngưỡng là giá trị thử nghiệm, cần hiệu chuẩn trên mô hình thực tế và không đảm bảo phân loại đúng trong mọi điều kiện.

## API V1

| Thành phần | Endpoint | Mô tả |
|---|---|---|
| ESP8266 | /api/data | Mẫu cảm biến mới nhất dạng JSON |
| ESP8266 | /api/health | Trạng thái cảm biến |
| Backend | /api/current | Trạng thái online và mẫu mới nhất |
| Backend | /api/history | Tối đa 120 mẫu gần nhất |
| Backend | /api/events | Tối đa 100 sự kiện trạng thái gần nhất |
| Backend | /api/export.csv | Tải các mẫu đã lưu dưới dạng CSV |
