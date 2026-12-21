# Railway IoT V1 — nâng cấp thuật toán rung

## Phạm vi và cách chạy

Firmware vẫn là `firmware/Railway_ESP8266/Railway_ESP8266.ino`. Dashboard V1 truy cập tại `/v1`. Tất cả chế độ sau đều thuộc V1, dùng chung 2 MPU6500, NodeMCU ESP8266, 200 Hz, ±4 g, hệ số 9,80665/8192 m/s²/LSB, DLPF 41 Hz và bus I²C 100 kHz. Bản đối chứng chính là commit `21dea8a` của repo trước nâng cấp. Mã nguồn firmware ban đầu cũng được lưu ở `analysis/reference/Railway_ESP8266_original.ino.txt`.

| Chế độ | Cửa sổ | Bước | Xác nhận bất thường | Phục hồi |
|---|---:|---:|---|---|
| V1 ban đầu (đối chứng) | 100 | 100 | median 5 < 0,45 | median ≥ 0,45 |
| Consecutive | 100 | 100 | 2 cửa sổ dưới 0,45 | 2 cửa sổ ≥ 0,45 |
| Hysteresis | 100 | 100 | 2 cửa sổ dưới 0,45 | 2 cửa sổ ≥ 0,55 |
| Sliding (mặc định) | 100 | 25 | dưới 0,45 liên tục 500 ms | ≥ 0,55 liên tục 500 ms |

Cài ESP8266 Arduino Core 3.1.2, mở sketch, chọn NodeMCU 1.0 (ESP-12E Module), Verify rồi Upload vào đúng COM. Dùng Serial Monitor 115200 baud. Có thể ghi đè lựa chọn chế độ trong `makeConfig()` trong sketch hoặc dùng macro `RAILWAY_CONSECUTIVE` / `RAILWAY_HYSTERESIS` khi biên dịch. Ngưỡng thử nghiệm nằm trong `Config` ở `v1_algorithm.h`. Đổi ngưỡng tại makeConfig hoặc giá trị mặc định và biên dịch lại.

```powershell
arduino-cli compile --fqbn esp8266:esp8266:nodemcuv2 firmware/Railway_ESP8266
# Consecutive:
arduino-cli compile --fqbn esp8266:esp8266:nodemcuv2 --build-property compiler.cpp.extra_flags=-DRAILWAY_CONSECUTIVE firmware/Railway_ESP8266
# Hysteresis:
arduino-cli compile --fqbn esp8266:esp8266:nodemcuv2 --build-property compiler.cpp.extra_flags=-DRAILWAY_HYSTERESIS firmware/Railway_ESP8266
```

Chạy backend và frontend theo README. V1 mới gửi identity firmware/algorithm; collector V1 dùng khoảng nghỉ 80 ms, dashboard V1 150 ms, API cũ vẫn sử dụng được.

## Công thức và cấu trúc quyết định

Với N=100 số đếm ADC thô trên mỗi trục, đặt S = tổng x, Q = tổng x² và k = 9,80665/8192. RMS rung của một cảm biến là:

`A = k × sqrt(Σ_trục (N×Q − S²)) / N`.

Đây chính xác là RMS ba trục sau khi loại trung bình từng trục, tương đương phép tính phương sai Welford trong V1 ban đầu. Dùng số nguyên 64 bit cho tổng và biểu thức năng lượng giúp tránh mất độ chính xác khi trừ nền DC lớn. Bình phương từng mẫu int16 nằm trong int32; ring chứa 100 cặp, cập nhật bằng cộng mẫu mới và trừ mẫu cũ, chỉ lấy căn khi cần quyết định.

`R = A2 / (A1 + 0,000001)` chỉ có ý nghĩa khi A1 ≥ 0,30. Với Hysteresis/Sliding, nếu cả A1 và A2 < 0,30 sẽ ra NO_VIBRATION, nếu A1 thấp nhưng A2 ≥ 0,30 sẽ ra UNCERTAIN. Tín hiệu lỗi hoặc bão hòa không tham gia RMS; cửa sổ bị ngắt được thu lại từ mẫu mới. Các ngưỡng hiện tại là giả thuyết cần hiệu chuẩn thực tế, không phải ngưỡng đã có nhãn sự cố.

```mermaid
flowchart TD
  A[Deadline 5 ms, lấy cặp XYZ] --> B{I2C lỗi?}
  B -- Có --> E[SENSOR_ERROR]
  B -- Không --> C{Bão hòa hoặc mất deadline?}
  C -- Bão hòa --> F[CLIPPED]
  C -- Mất deadline --> U[UNCERTAIN]
  C -- Hợp lệ --> D[Ring 100 mẫu, bước 25]
  D --> G{A1 đủ kích thích?}
  G -- Không, A2 thấp --> H[NO_VIBRATION]
  G -- Không, A2 cao --> W[UNCERTAIN do A1 yếu]
  G -- Có --> I[Tính R]
  I --> J{R dưới 0,45?}
  J -- Có --> K[SUSPECT, đếm thời gian]
  K --> L[ABNORMAL sau 500 ms]
  J -- Không --> M{Đã giữ alarm?}
  M -- Không --> N[NORMAL]
  M -- Có --> O[Giữ alarm tới khi R ≥ 0,55 liên tục 500 ms]
  E --> P[Reset cửa sổ/evidence, giữ alarm]
  F --> P
  U --> P
  H --> Q[Reset evidence, giữ alarm]
  W --> Q
```

Biểu đồ minh họa chế độ Sliding. Khi chưa đủ 100 mẫu, trạng thái ban đầu WARMING_UP. Sau lỗi, trạng thái chất lượng lỗi được giữ đến khi có một cửa sổ mới đủ 100 cặp. Một cảnh báo đã xác nhận được giữ qua NO_VIBRATION, UNCERTAIN, SENSOR_ERROR, CLIPPED. Chỉ các cửa sổ đủ kích thích và đạt điều kiện phục hồi mới xóa cảnh báo (hoặc khởi động lại thiết bị). R nằm giữa hai ngưỡng sẽ giữ alarm đã xác nhận, đồng thời reset bằng chứng thời gian nếu điều kiện liên tục bị gián đoạn. LED đỏ theo alarm, buzzer chỉ kêu ở trạng thái ABNORMAL, LED vàng theo lỗi/chưa đủ chất lượng hoặc nghi ngờ, LED xanh theo tín hiệu hợp lệ/không có rung và chưa có alarm.

Các cửa sổ 500 ms chồng lấn 75% không độc lập. Mỗi kết quả Sliding cách nhau 125 ms. Xác nhận tính theo micros từ cửa sổ đầu đáp ứng điều kiện, cần thêm 500 ms liên tục. Vì vậy 125 ms là khoảng cập nhật, không phải thời gian phát hiện toàn phần.

## Dữ liệu và chẩn đoán

Giữ `/api/data`, `/api/health`, JSON cũ và API backend. `filtered_ratio` trong V1 mới biểu diễn R đang dùng xác nhận thời gian, không còn là trung vị số học. `filter_count` biểu diễn số kết quả dưới ngưỡng liên tục. Các khóa mới gồm identity, rate mục tiêu/thực đo, cửa sổ/bước/chồng lấn, số mẫu, signal_quality, alarm_active, durations, lỗi I²C, missed_samples_total, overruns, processing_time_us, raw_dropped và free_heap. CSV export giữ cột cũ với các cột mới nối phía sau.

- Deadline 5 ms chạy liên tục và không lấy bù nhiều mẫu. Nếu trễ >1,5 ms hoặc đọc cảm biến vượt deadline kế tiếp, cửa sổ bị ngắt; `overruns` đếm lần vi phạm kể từ lần xuất JSON trước; `missed_samples_total` đếm tick bị bỏ qua trong boot. `actual_sampling_rate_hz` dùng khoảng thời gian từ mẫu đầu đến cuối của cửa sổ tốt. `processing_time_us` đo thời gian cập nhật bộ xử lý và phân loại, không bao gồm I²C, UART, HTTP. Các thao tác HTTP được chia nhỏ, ưu tiên deadline lấy mẫu, không dùng delay chờ khởi động lại cảm biến.
- Logger backend chỉ đọc snapshot mới nhất, vì vậy sequence bị thiếu có thể là cửa sổ chưa được poll, khác với mất mẫu ADC. Để đánh giá timing và tái lập cửa sổ trượt, ghi raw qua USB serial.

```powershell
python -m pip install pyserial matplotlib
python analysis/capture_v1.py COM5 capture_normal.csv --seconds 60
g++ -std=c++11 -O2 analysis/replay_raw_v1.cpp -o replay_raw_v1.exe
.\replay_raw_v1.exe capture_normal.csv > replay.csv
```

Đóng Serial Monitor khi dùng script. Logger gửi lệnh `r` để chuyển sang gói nhị phân 25 byte, `s` khi kết thúc để tiếp tục JSON serial. Dữ liệu có sequence, micros, 6 giá trị ADC int16, cờ sức khỏe/clip/timing, CRC16. UART thiếu chỗ sẽ bỏ gói và tăng raw_dropped, không chờ ghi. Không nối hai phiên raw thành một file. Ghi nhãn độc lập theo thời điểm bắt đầu/kết thúc, vị trí lắp, trạng thái mối nối, mức kích thích và điều kiện motor. Đo lặp lại nhiều lượt bình thường, lỏng, va đập, mức rung thấp và cao trong mô hình. Giữ nguyên phiên/boot khi chia tập hiệu chuẩn và kiểm tra.

## Backtesting CSV thực tế

```powershell
python analysis/backtest.py "C:\Users\PC\Downloads\railway.csv"
```

Kết quả tại `analysis/results/` gồm bảng CSV, boot summary, JSON và PNG. CSV gốc có 5.499 dòng, 902 SENSOR_ERROR, 76 CLIPPED. Bốn boot có dạng ID và bộ đếm phù hợp firmware ban đầu được chọn theo heuristic (không có firmware_version cũ nên không thể xác minh tuyệt đối). Có 3.810 dòng, 3.414 sau bỏ SENSOR_ERROR và 3.399 sau bỏ cả CLIPPED. Trong đó 366 cửa sổ có tỷ lệ hợp lệ, 141 chuỗi liền sequence; 118/141 = 83,69% ngắn hơn 5 cửa sổ. 106 dòng NO_VIBRATION có A1 < 0,30 nhưng A2 ≥ 0,30. Các boot khác được báo riêng vì khác cấu trúc/bộ đếm có thể tích lũy.

| Phương pháp replay | Chuỗi có alarm | Số lần vào alarm | Tỷ lệ cửa sổ có R được phân loại | Độ trễ trung vị quy ước (ms) |
|---|---:|---:|---:|---:|
| Median 5 | 14 | 14 | 23,50% | 2500 |
| Median 3 | 30 | 30 | 43,72% | 1500 |
| Consecutive (đối chứng 2 low liên tiếp) | 36 | 38 | 80,33% | 1000 |
| EWMA α=0,4 | 65 | 66 | 100% | 500 |
| Hysteresis + consecutive | 43 | 32 | 83,06% | 1000 |

Các chỉ số trên tính trên RMS từng cửa sổ 500 ms quan sát được, không ghép qua sequence thiếu. Độ trễ quy ước tính từ đầu cửa sổ đầu tiên có R thấp đến lần vào alarm trong chuỗi; không có mốc sự cố vật lý trong CSV. Hysteresis có thể giữ alarm qua đoạn mất kích thích, nên số chuỗi có alarm và số lần vào alarm khác nhau. Consecutive trong bảng dùng quy tắc đối chứng đơn giản không giữ latch qua đoạn mất R, để tái lập con số 36. Firmware Consecutive giữ latch và yêu cầu phục hồi hai cửa sổ để xử lý lỗi/mất rung. Chỉ số chuyển trạng thái bao gồm SUSPECT/UNCERTAIN, không phải số báo giả. Không suy ra precision/recall hoặc false alarm theo sự cố vật lý từ cột status tự sinh.

CSV không có XYZ thô nên không thể phát lại đúng Sliding từ file này. Kiểm tra Sliding riêng bằng tín hiệu tổng hợp dưới đây; cần raw mới để đối chiếu với điều kiện thực.

## Kiểm thử và tài nguyên

```powershell
g++ -std=c++11 -O2 -Wall -Wextra tests/v1_algorithm_test.cpp -o v1_algorithm_test.exe
.\v1_algorithm_test.exe
python tests/test_v1_analysis.py
cd backend
python -m unittest -v test_server test_dispatch
```

C++ kiểm tra tính toán RMS với gia tốc DC, biên ADC, ring đẩy mẫu cũ, các trạng thái cả ba chế độ, hysteresis, lỗi, clip, mất deadline, giữ alarm và phục hồi, wrap micros. Python kiểm tra phân nhóm, mất sequence, CRC gói raw và API/SQLite.

Kết quả trên dữ liệu giả lập (mỗi bài thử 500 trường hợp bằng tín hiệu sin 5, 10, 20, 30, 40 Hz và 100 pha thời điểm chuyển trạng thái, A1=1 m/s², R bình thường 0,8 và bất thường 0,2):

| Kiểm tra | V1 ban đầu | V1 Sliding |
|---|---:|---:|
| Bất thường kéo dài | 500/500 | 500/500 |
| Độ trễ p95 từ thời điểm bước R thay đổi | 1835 ms | 980 ms |
| Độ trễ tối đa trên tập thử | 1865 ms | 1005 ms |
| Bất thường trong 1 giây | 0/500 | 500/500 |
| Xung R thấp 100 ms (Sliding) | — | 0/500 |
| R luân phiên 0,42/0,48 (Sliding) | — | 0/500 |

Ở khởi động lạnh, Sliding phát hiện tín hiệu thấp liên tục sau 1000 ms; V1 ban đầu cần khoảng 2500 ms. Kết quả mô phỏng đạt mục tiêu p95 ≤1,5 giây. Xung <500 ms có thể chỉ tạo SUSPECT hoặc bị trung bình hóa, và R thấp kéo dài mới kích hoạt alarm.

Build ESP8266 Core 3.1.2, NodeMCU 1.0:
| Tài nguyên | V1 ban đầu | V1 Sliding |
|---|---:|---:|
| RAM tĩnh (DATA+RODATA+BSS) | 29.580 B | 35.896 B |
| IRAM kể cả cache | 61.051 B | 61.071 B |
| Flash code | 277.604 B | 256.500 B |

Detector chiếm khoảng 1,8 KB trên host, ring chứa 100 × 16 B cặp raw/timestamp; RAM tĩnh tổng tăng 6.316 B chủ yếu cho ring và buffer JSON/HTTP cố định. Flash giảm do không còn HTTP server đồng bộ nặng. Rolling RMS cập nhật số lượng phép cộng/trừ cố định mỗi mẫu, căn bậc hai mỗi hop. Host benchmark gồm tạo waveform, không phải CPU load hoặc heap của ESP. Build Vue V1 (script và template) thành công. Không có cổng COM trên máy kiểm thử nên tốc độ ADC thực tế, độ trễ mạng end-to-end, free_heap thực tế và hiệu ứng tải Wi-Fi chưa được đo trên phần cứng.

Đề xuất dùng Sliding mặc định cho thử nghiệm tiếp theo vì độ trễ và khả năng bắt sự kiện 1 s tốt trong bộ kiểm thử. Phải đo lại khi Wi-Fi và raw logger cùng chạy. Mục tiêu phần cứng nên được xác nhận bằng rate thực đo gần 200 Hz, không mất mẫu trong cửa sổ hợp lệ, p95 end-to-end ≤1,5 s, tỷ lệ phát hiện không thấp hơn V1 và báo giả/giờ không cao hơn trên các phiên giữ lại có nhãn thật. So sánh hoặc chỉnh ngưỡng dựa trên chính mô hình, vị trí gắn và phổ tần thực tế. Tỷ số hướng giảm chưa đánh giá được mọi hiện tượng khuếch đại ở S2; cần nhãn để biết có cần ngưỡng trên hay không.

Tham khảo: [MPU6500 Product Specification](https://product.tdk.com/system/files/dam/doc/product/sensor/mortion-inertial/imu/data_sheet/mpu-6500-datasheet2.pdf), [SKF Introduction Guide to Vibration Monitoring](https://www.skf.com/binaries/pub12/Images/0901d196802179ea-JM02001_Introduction_Guide_to_Vibration_Monitoring_2017_tcm_12-312756.pdf), [NASA RCM Guide](https://www.nasa.gov/wp-content/uploads/2023/06/nasa-rcmguide.pdf).
