# RailGuard V2

## 1. Audit và phạm vi

| Hạng mục | V1 thực tế | V2 |
|---|---|---|
| Vi điều khiển | ESP8266 NodeMCU (ESP-12E) | Giữ nguyên, core 3.1.2 |
| Cảm biến | MPU6500, I2C 0x68/0x69, D2/D1, 3,3 V | Giữ nguyên địa chỉ, chân và dải ±4g, DLPF 41 Hz |
| Thu mẫu | Khoảng 200 Hz, cửa sổ 100 mẫu | Deadline 5 ms, timestamps, sequence, ring 512 mẫu |
| Phân tích | RMS bỏ DC, tỷ số, median 5, ngưỡng 0,45 | V1 đối chứng + FFT 256 + EWMA + Decision Tree tùy dữ liệu |
| Giao tiếp | Wi-Fi AP, HTTP JSON | Giữ API V1, thêm API V2; USB logger nhị phân CRC |
| Lưu trữ | SQLite, lịch sử V1 | Bảng rg_* riêng, LittleFS baseline và nhật ký nút 16 chuyển trạng thái |
| Giao diện | Vue 3/PWA, 3 trang V1 | V2 light dashboard theo prototype, V1 tại /v1 |
| LED/còi | Không có driver hay chân điều khiển trong repo V1 | Cảnh báo dashboard và nhật ký trên ESP. Chưa có chân xác minh để điều khiển LED/còi ngoài |

V1 đã được compile và kiểm thử trước khi thêm V2. Workspace hiện không có thư mục Git nên không tạo tag. Firmware V1, App.vue, LiveChart.vue và DispatchPage.vue được giữ riêng.

## 2. Chạy và nạp thiết bị

1. Mở Arduino IDE, chọn NodeMCU 1.0 (ESP-12E Module), board core ESP8266 3.1.2.
2. Mở sketch `firmware/RailGuard_V2/RailGuard_V2.ino`, compile và upload qua USB vào đúng cổng COM của thiết bị. Không đổi dây.
3. Serial 115200 in SSID và mật khẩu ngẫu nhiên khi khởi động, sau đó chuyển sang khung nhị phân liên tục. Đóng Serial Monitor trước khi chạy logger. Kết nối Wi-Fi Railway-IoT.
4. Build frontend và chạy backend như README. Nếu đã dùng chế độ demo, xóa biến môi trường `Remove-Item Env:ESP_URL -ErrorAction SilentlyContinue` rồi restart backend. API V1 cũ vẫn hoạt động với firmware V2.
5. Mở dashboard Live. Nếu firmware V1 đang chạy, V2 hiển thị dữ liệu RMS của V1 và yêu cầu nạp V2. Khi chưa có kết nối, không tạo số đo giả.
6. Nếu trang Hiệu chuẩn báo LittleFS chưa khởi tạo, chỉ chọn nút khởi tạo khi đã xác nhận có thể định dạng riêng vùng LittleFS. Firmware không tự format khi boot. Lần format đầu có thể tạo gián đoạn lấy mẫu, hệ thống đánh dấu dữ liệu cũ/không hợp lệ.
7. Siết chắc mối nối, cố định vị trí cảm biến và tốc độ motor. Nhập điều kiện kích rung, xác nhận và chạy hiệu chuẩn 60 cửa sổ hợp lệ (~77 s ở 200 Hz). Nếu nhiễu, dữ liệu mất hoặc phân bố không ổn định, hiệu chuẩn thất bại và baseline trước được giữ. Khôi phục baseline cũ từ cùng trang nếu cần.

Rollback V1 bằng sketch `firmware/Railway_ESP8266/Railway_ESP8266.ino` và trang `http://127.0.0.1:8000/v1`. SQLite giữ các bảng V1 và V2 riêng.

## 3. Thu dữ liệu thật và TinyML

Backend chạy chỉ với thư viện chuẩn Python. Logger và công cụ huấn luyện cần thêm:

```powershell
cd backend
python -m pip install -r requirements-training.txt
# Thay COM4 bằng cổng ESP thực tế, ghi setup và nhãn theo trạng thái vật lý.
python collect_raw.py --port COM4 --output data/raw/setup01-normal-01.csv --setup setup01 --label NORMAL --motor fixed-5V --mounting fixed --seconds 30
```

Lặp ít nhất 20 phiên độc lập cho từng nhãn NORMAL, LOOSE, SEVERELY_LOOSE, DISCONNECTED. Thay filename mỗi phiên, dùng cùng setup_id khi chưa đổi bố trí/mounting. Nếu không phân biệt hai mức lỏng, thu đủ phiên và dùng --merge-loose. Thu thêm MOTOR_OFF, NOISE, SENSOR_ERROR để kiểm tra chất lượng. Không dùng dự đoán V1 để tạo nhãn. Với mỗi lượt đổi trạng thái cần ghi thời điểm tác động riêng để đo độ trễ. CSV chứa gia tốc ba trục hai cảm biến theo m/s², timestamps microsecond từ lúc boot, sequence, flags, metadata phiên. Logger bỏ gói lỗi CRC và báo số mẫu bỏ lỡ; phiên chưa hoàn tất có đuôi .partial.

```powershell
python train_railguard.py "data/raw/*.csv" --output data/training/run-01
# Sau khi kiểm tra metrics.json và kết quả parity:
python train_railguard.py "data/raw/*.csv" --output data/training/run-02 --install
```

Pipeline chia nhóm theo setup_id 60/20/20, yêu cầu mỗi tập có đủ nhãn. Chọn depth Decision Tree bằng validation, thử time-only và time+FFT, so sánh Random Forest nhỏ và đối chứng V1/EWMA. Test độc lập chỉ được sử dụng sau khi chọn ứng viên. Model có kiểm tra ngoài miền huấn luyện, xuất model.h, model_meta.json, feature_manifest.json, features.csv, metrics.json, confusion.csv và model_vectors.csv khi qua gate. --install chỉ sao chép header khi ứng viên đạt gate validation và đối chiếu C++ native thành công. Compile lại firmware và upload để bật model. Header mặc định trả UNAVAILABLE; không có mô hình/độ chính xác giả.

## 4. Thuật toán và dữ liệu

- V1 tiếp tục xử lý từng 100 mẫu, median 5 và threshold 0,45. Threshold là tham số đối chứng sơ bộ, cảnh báo RATIO_ALERT của V2 ở mức WARNING cho tới khi có kiểm chứng hướng biến thiên trên dữ liệu thật.
- V2 xử lý 256 mẫu không overlap. FFT radix-2 Hann symmetric, PSD một phía theo fs thực, tổng công suất ba trục, bỏ DC. [Feature manifest](../backend/feature_manifest.json) khóa thứ tự, đơn vị và quy tắc. DLPF 41 Hz làm dải 45–80 Hz chỉ phù hợp khảo sát; không dùng dải này trong ML mặc định.
- EWMA α=0,2, độ lệch tuyệt đối chuẩn hóa bằng MAD với floor 0,02. Ngưỡng thử 3, phục hồi dưới 2, H=100×max(0,1−min(1,d/6)). Kiểm tra điều kiện RMS và fs. Các giá trị cần tune bằng validation vật lý. Health Index là chỉ số tín hiệu.
- Gate chất lượng kiểm tra hai cảm biến, saturation, timestamp/gap, 180–220 Hz và nguồn rung tối thiểu 0,30 m/s² (giá trị ban đầu từ V1). Mất dữ liệu hoặc baseline không hợp lệ tạo UNKNOWN/SENSOR_ERROR. Hysteresis và cửa sổ liên tiếp giúp hạn chế cảnh báo ngắn. ML severe cần 2 cửa sổ, loose cần 3. Khi chưa train, dùng V1+EWMA ở mode DEGRADED.
- ESP8266 single-core: đọc I2C ưu tiên theo deadline, FFT thực hiện từng nhóm tối đa 32 phép tính, HTTP đọc/ghi chunk theo khoảng thời gian giữa các deadline. Flash chỉ ghi khi hiệu chuẩn/rollback hoặc chuyển trạng thái quan trọng; nếu phát sinh gap, cửa sổ liên quan bị loại. Đo thực trên board là bước bắt buộc để xác minh jitter, sample rate và giới hạn heap.
- LittleFS lưu hai slot baseline có CRC, thế hệ và thông số motor, phiên bản feature. Journal cục bộ tối đa 16 chuyển trạng thái, ghi định kỳ theo thay đổi có ý nghĩa; các khoảng trống do ghi flash chỉ giữ RAM cho tới lần ghi tiếp. Backend nhận lại các sự kiện cũ đã ghi khi reconnect, dùng boot+seq chống trùng. Thời gian sự kiện trước boot hiện tại là thời điểm nhận sau restart, vì thiết bị chưa có RTC đồng bộ.

## 5. API và nghiệp vụ

HTTP backend giữ tất cả đường dẫn V1. V2 sử dụng:

| Endpoint | Chức năng |
|---|---|
| GET /api/v2/status | Snapshot, measurement, transport, timing, model, baseline |
| GET /api/v2/history?limit=150&from=... | Lịch sử thực trong SQLite |
| GET /api/v2/spectrum | Phổ S1/S2 từ cửa sổ ESP, đơn vị PSD |
| GET /api/v2/window | 256 cặp mẫu cửa sổ gần nhất, ESP truyền nhị phân gọn để backend chuyển JSON |
| GET /api/v2/events?state=ALL&level=ALL | Sự kiện và nhật ký xử lý |
| POST /api/v2/events/{id}/ack | actor, note |
| POST /api/v2/events/{id}/maintenance | actor, note, state, outcome PASS/FAIL, confirmed khi đóng |
| POST /api/v2/calibration/start | confirmed=true, context motor |
| GET /api/v2/calibration/status | Job, progress, baseline |
| POST /api/v2/calibration/rollback | confirmed=true |
| POST /api/v2/storage/init | confirmed=true, chỉ khi vùng LittleFS chưa mount |
| GET /api/v2/export.csv?kind=telemetry hoặc events | CSV UTF-8 BOM |

Workflow OPEN → ACKNOWLEDGED → IN_PROGRESS → AWAITING_VERIFICATION → CLOSED. Nếu kiểm tra FAIL, vẫn IN_PROGRESS. Đóng yêu cầu cần xác nhận, ghi chú và phép đo NORMAL mới hợp lệ sau kiểm tra. ACK và nghiệp vụ không sửa measurement. Backend giữ lịch sử bằng SQLite; demo dùng dữ liệu mô phỏng và localStorage riêng. Mẫu lặp không gia hạn trạng thái LIVE, stale sau 3×1,28 s và offline sau 10 s. Backend local mặc định 127.0.0.1, actor là tên người xử lý do người dùng cung cấp; chưa triển khai xác thực nhiều vai trò.

## 6. Kiểm thử

```powershell
# Từ thư mục backend
python -m unittest -v test_server test_dispatch test_logger test_features test_training test_railguard
# Từ thư mục gốc (g++ cài sẵn)
g++ -std=c++11 -O2 backend/condition_test.cpp -o backend/data/condition-test.exe
& .\backend\data\condition-test.exe
g++ -std=c++11 -O2 backend/decision_test.cpp -o backend/data/decision-test.exe
& .\backend\data\decision-test.exe
# Frontend
cd web
npm.cmd run build
cd ..
node web/test_ui.mjs
```

Trên máy hiện tại Arduino CLI nằm tại `E:\Arduino\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe`. Compile sketch V1/V2 bằng `compile --fqbn esp8266:esp8266:nodemcuv2 firmware/RailGuard_V2` (thay path sketch nếu kiểm tra V1).

Các gate đã thực hiện:

| Giai đoạn | Kết quả |
|---|---|
| V1 nền | 13 test backend, build PWA và compile firmware thành công |
| Logger | CRC, phục hồi gói phân mảnh, compile V2 |
| FFT | Sin 25 Hz, gate invalid, 10 cửa sổ C++/Python với rtol 0,002, atol 0,00002 |
| EWMA | Native C++: baseline, drift, lỗi và phục hồi, context |
| ML | Group split, header export/host C++ parity, OOD bằng vector unit test |
| Decision | Native C++: degraded, cảnh báo, ML severe giả lập trong unit test, recovery, OOD |
| Backend | API, dedup, stale, workflow, export và lưu trạng thái qua restart |
| Dashboard | Build PWA, Chromium desktop 1440px/mobile 390px, demo scenario, ACK, kiểm tra, chặn đóng, xác minh, calibration, V1 |

Gate cuối: 24 kiểm thử Python đạt, 2 chương trình kiểm thử C++ condition/decision đạt, kiểm thử Chromium đạt, Vue/PWA build thành công. ESP8266 V2 compile dùng 57.672/80.192 byte RAM tĩnh và 303.940/1.048.576 byte mã flash; đây là báo cáo build, không phải phép đo heap runtime.

Các phép đối chứng C++ dùng vector tổng hợp kiểm thử chỉ để kiểm tra công thức và mã xuất, không phải kết quả nghiên cứu. Các phép đo timing, RAM heap động, latency cảnh báo, độ chính xác phân loại, chỉ số bỏ sót/cảnh báo nhầm và độ ổn định Wi-Fi phải đo từ phần cứng và tập test có nhãn. ESP8266 V2 đã compile thành công, chưa được nạp vào board trong phiên làm việc này. Không có dataset raw có nhãn trong repo, nên TinyML hiện UNAVAILABLE. Bản mẫu phục vụ nghiên cứu lab.
