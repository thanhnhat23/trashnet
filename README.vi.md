<p align="center"><img src="docs/trashnet.svg" width="84" height="84" alt="Logo TrashNet"></p>
<h1 align="center">TrashNet</h1>
<p align="center">Mô hình thùng rác tự động để bàn dành cho sinh viên và nhóm nghiên cứu thử nghiệm phân loại rác tại nguồn.</p>
<p align="center"><a href="#kiến-trúc-và-giao-thức-truyền-dữ-liệu">Giao thức</a> · <a href="README.md">English · Full setup and benchmarks</a></p>

## TrashNet giải quyết vấn đề gì?

Khi bỏ rác vào thùng nhiều ngăn, mỗi người phải tự nhận biết loại rác và chọn đúng ngăn. Nếu bỏ nhầm, người thu gom phải tách lại phần rác đã lẫn vào nhau. TrashNet tự động hóa khâu này. Người dùng đặt từng món lên khay, máy nhận diện, chọn ngăn và đưa món đó vào ngăn tương ứng.

Với nhóm phát triển, khó khăn tiếp theo là tìm nguyên nhân khi rác rơi sai ngăn. Mô hình nhận diện sai, phần mềm chọn sai ngăn hay cơ cấu quay lệch? TrashNet hiển thị ảnh chụp, dự đoán, ngăn đã chọn và trạng thái cơ cấu để nhóm có thể kiểm tra từng bước.

| Ảnh khác nhau trong bộ dữ liệu | Lớp nhận diện | Ngăn chứa | mAP50 trên 98 ảnh camera | Kiểm thử phần mềm |
|---:|---:|---:|---:|---:|
| 5.528 | 6 | 4 | 95,55% | 168/168 đạt |

## Hệ thống hoạt động như thế nào?

Trong cấu hình tiêu chuẩn, **ESP32-CAM** gửi ảnh đến máy chủ **FastAPI** chạy trên máy tính trong mạng nội bộ. **YOLO** nhận diện 6 loại rác. Máy chủ chọn một trong 4 ngăn, kiểm tra lại vật trên khay rồi gửi lệnh cho **ESP32 điều khiển**. Mạch này vận hành mâm xoay, cơ cấu hất và nắp, đồng thời gửi trạng thái cùng số đo cảm biến về máy chủ.

![Luồng ảnh từ CAM đến máy tính, lệnh tới actuator và phản hồi về Studio](docs/system.svg)

## Chức năng chính

- **Phân loại rác** theo từng lượt hoặc tự động. Người vận hành có thể xem trực tiếp khi nào máy chọn ngăn hoặc giữ vật trên khay.
- **Giám sát phần cứng** qua trạng thái kết nối, khối lượng ở ngăn 2 và mức đầy ở ngăn 3. Người vận hành có thể căn mâm và hiệu chuẩn cân trên web.
- **Đánh giá kết quả** bằng cách đối chiếu ảnh với dự đoán, xem số lượt theo ngày và xuất lịch sử ra CSV.
- **Cải thiện mô hình** bằng cách thu ảnh và gắn nhãn trong [Collector](server/collect_app.py), rà lại mẫu chưa chắc chắn và [huấn luyện lại](run_train.bat).

## TrashNet Studio

Studio hỗ trợ tiếng Việt và tiếng Anh. Các ảnh dưới đây ghi lại sáu lượt phân loại bằng mô hình đi kèm dự án. Bộ mô phỏng cung cấp luồng ảnh lưu sẵn, số đo cân và phản hồi của động cơ. Dự án còn có [ứng dụng Flutter](mobile/lib) với hai chế độ kết nối máy chủ và chạy độc lập.

![Studio nhận ra viên pin, hiển thị điểm từng ngăn và trạng thái thiết bị](docs/studio-live.png)

**Lượt vừa cân** cho biết khối lượng tăng thêm trong một lần phân loại. **Giá trị hiện tại trong thùng** tính theo số cân thực tế ở ngăn 2. Trong ảnh, viên pin nặng 24 g, tương đương 48 đ. Cả thùng đang chứa 144 g, tương đương 288 đ với đơn giá 2.000 đ/kg. Lấy hết vật ra thì số đo trực tiếp về 0 g và 0 đ.

Trên **Live**, hai cảm biến và cân nằm cùng hàng dưới nút **Chụp khay trống**. Web hiển thị 0 khi cân báo âm hoặc lệch không quá 2 g so với điểm 0. Dấu gạch ngang cho biết chưa có số đo. Mở **Chi tiết AI** để xem điểm từng lớp và thời gian xử lý.

**Lịch sử** và CSV giữ số tiền tại thời điểm cân. **Thống kê** tính tổng giá trị bằng cách nhân khối lượng tích lũy của từng loại với đơn giá hiện tại rồi cộng lại. Khi lưu giá ở **Thiết bị**, cả tổng giá trị và giá trị trong thùng đều cập nhật. **Cài đặt** cho phép chỉnh ngưỡng và lưu mẫu cần xem lại.

![Sáu ảnh phân loại trong Lịch sử](docs/studio-history.png)

### Đổi đơn giá thì số tiền thay đổi thế nào?

Hai lượt cân trong ảnh trên có tổng khối lượng 144 g. Với giá 2.000 đ/kg, Lịch sử ghi 48 đ cho viên pin và 240 đ cho bo mạch. Khi tăng giá lên 5.000 đ/kg trong **Thiết bị**, tab **Thống kê** đang mở cập nhật tổng giá trị thành 720 đ. Hai bản ghi cũ vẫn có tổng tiền 288 đ.

![Thống kê sáu lượt phân loại, hai lần cân và tổng giá trị 720 đ theo giá mới](docs/studio-stats.png)

<details>
<summary>Thiết bị · Thử nhanh, hiệu chuẩn cân và đặt đơn giá</summary>

![Các nút điều khiển và thùng 144 g theo đơn giá mới 5.000 đ/kg](docs/studio-devices.png)

</details>

<details>
<summary>Cài đặt · Ngưỡng từng lớp và kết quả đánh giá mô hình</summary>

Khi nạp YOLO, máy chủ đối chiếu mã SHA-256 của tệp trọng số với [báo cáo đánh giá](docs/split-evaluation.json). Studio chỉ hiển thị kết quả hai tập ảnh khi mã khớp. Sau khi thay trọng số, hãy tạo lại báo cáo rồi khởi động lại máy chủ.

![Ngưỡng theo lớp và kết quả đánh giá trên 98 ảnh camera và 998 ảnh hỗn hợp](docs/studio-settings.png)

</details>

## Cách AI chọn ngăn và điều khiển cơ cấu

1. Khi bật tự động, mặc định máy kiểm tra mỗi 3 giây và cần thấy vật hai lần liên tiếp. Một lượt phân loại thường dùng 5 ảnh. Ít nhất 3 ảnh đạt ngưỡng phải cùng chọn một ngăn chuyên biệt.
2. Bộ xử lý ảnh kiểm tra đường biên để hạn chế nhận bóng mềm và thu gọn khung pin khi thấy biên vật rõ. Ở chế độ tự động, ít nhất một phần ba diện tích khung nhận diện phải nằm trong vùng khay. Ảnh khay trống giúp tìm vật khi YOLO bỏ sót và lưu vị trí hai cạnh khay. Nếu hai khung hình liên tiếp cho thấy khay lệch, Auto tạm dừng. Khi cạnh bị che, hệ thống có thể bỏ sót độ lệch.
3. Ngay trước khi gửi lệnh, máy kiểm tra lại chuyển động, tay, số vật và vị trí. Nếu actuator báo bận, máy kiểm tra lại trước khi thử gửi tiếp. Lệnh điều khiển cơ khí thủ công bỏ qua nhận diện.
4. Máy theo dõi mã tác vụ để biết khi nào khay hoàn tất. Nếu phản hồi nhận lệnh không rõ ràng, máy báo lỗi để tránh gửi lặp.

| Ngăn | Nhóm | Cơ cấu |
|---|---|---|
| 1 | Giấy | Hất tại vị trí gốc |
| 2 | Pin và điện tử | Cân trước và sau bằng HX711, tính giá trị theo đơn giá |
| 3 | Khẩu trang, kim loại hoặc vật đã xác nhận nhưng chưa đủ phiếu | CB1 đo mức đầy, CB2 nhận biết tay để mở nắp |
| 4 | Nhựa | Quay nửa vòng, hất rồi quay về |

## Chạy thử trên Windows

Chạy `.\run_server.bat` rồi mở [Studio](http://localhost:8000). Bấm **EN** hoặc **VI** để chuyển ngôn ngữ. Trình duyệt nhớ lựa chọn và tải lại trang, vì vậy hãy lưu thay đổi trước. Nếu chưa có mạch, mở terminal khác và chạy `.\server\.venv\Scripts\python.exe scripts\fake_devices.py`, sau đó nhập hai địa chỉ in ra ở **Thiết bị**.

Để thu thập ảnh, chạy `.\run_collect.bat`, mở [Collector](http://localhost:8010) và rà lại lớp cùng khung trước khi huấn luyện bằng `.\run_train.bat`.

## Có cần nhập lại Wi-Fi khi đổi thứ tự bật nguồn?

Nếu AC đã lưu mạng, bật chia sẻ và hai mạch dùng cùng khóa ghép đôi thì không cần nhập lại.

- **AC bật trước** — CAM gửi yêu cầu trên các kênh khi khởi động. AC trả lời trên kênh router.
- **CAM bật trước** — CAM tiếp tục lắng nghe cả khi đang phát mạng cài đặt. Khi khởi động, AC chủ động gửi đề nghị đồng bộ.
- **CAM chưa vào Wi-Fi** — giữ AC đang chạy. Nếu chưa lưu mạng, CAM mở trang cài đặt sau khi thử đồng bộ. Nếu đã lưu mạng, CAM phát Wi-Fi cài đặt sau 4 lần ngắt kết nối hoặc 20 giây chưa nhận IP, tùy điều kiện nào đến trước.

Trong môi trường tin cậy, dùng điện thoại kết nối `TrashNet-CAM-XXXX`, chọn giữ kết nối dù không có Internet. Mở http://192.168.4.1 và nhập cùng mạng 2,4 GHz với AC. Nếu CAM đang kết nối được mạng cũ, vào mạng đó và mở http://trashnet-cam.local để đổi Wi-Fi.

Sau khi lưu, CAM khởi động lại và ưu tiên mạng vừa nhập. Điểm phát cài đặt tắt khi CAM nhận IP. Từ lần bật tiếp theo, CAM lại đồng bộ với AC. Kiểm tra đèn Cam trên Studio sau khi điện thoại trở về mạng chính.

Lần đầu, kết nối `TrashNet-ACTUATOR-XXXX`, mở http://192.168.4.1 và lưu Wi-Fi 2,4 GHz trên AC trong môi trường tin cậy. Khi AC đang rảnh, giữ BOOT 5 giây rồi thả để mở lại trang cài đặt. Xóa flash sẽ mất cấu hình đã lưu. Xem [hướng dẫn nạp, bảo quản khóa và sơ đồ nối dây](README.md#wi-fi).

## Kiến trúc và giao thức truyền dữ liệu

CAM cung cấp hình ảnh, máy tính chọn ngăn, còn AC điều khiển động cơ. Studio kết nối với máy tính qua hai luồng riêng để nhận video và trạng thái phân loại. Nếu hình bị đứng, bạn vẫn có thể kiểm tra tiến trình quay của mâm.

```mermaid
sequenceDiagram
    participant UI as Studio
    participant PC as FastAPI + YOLO
    participant C as ESP32-CAM
    participant A as Actuator
    UI->>PC: POST /api/v1/sort/capture
    PC->>C: GET /capture
    C-->>PC: Ảnh JPEG
    PC->>PC: Nhận diện, bỏ phiếu và kiểm tra khay
    PC->>A: POST /action kèm ngăn đích
    A-->>PC: HTTP 202 kèm job_id và boot_id
    loop Đến khi hoàn tất, AC khởi động lại hoặc hết hạn
        PC->>A: GET /status
        A-->>PC: Mã lệnh, bước chuyển động và số đo
        PC-->>UI: Cập nhật tiến trình qua SSE
    end
    PC-->>UI: Kết quả hoặc cảnh báo gián đoạn
```

| Kết nối | Giao thức và cổng mặc định | Dữ liệu và thời điểm gửi |
|---|---|---|
| Điện thoại → từng mạch | HTTP 80, `POST /wifi` | Khi bấm lưu, trang cài đặt gửi tên và mật khẩu mạng 2,4 GHz. |
| AC ↔ CAM | ESP-NOW, không dùng cổng IP | AC gửi tên mạng và mật khẩu trong gói tin được mã hóa và xác thực bằng AES-256-GCM. CAM xác nhận đã lưu. Mỗi mạch giữ riêng khóa API và địa chỉ server. |
| Hai mạch ↔ máy tính | mDNS, UDP 5353 | Hai mạch công bố dịch vụ `_trashnet._tcp`. Server công bố `_trashnet-server._tcp` khi bật mDNS. |
| Hai mạch → mạng nội bộ | UDP broadcast 5005 | Mỗi mạch gửi vai trò và địa chỉ HTTP khi nhận IP, sau đó khoảng 10 giây một lần. |
| Hai mạch → máy tính | HTTP 8000, `POST /api/v1/devices/heartbeat` | Khi nhận IP và khoảng 15 giây một lần nếu tìm thấy server. Gói tin gồm mã mạch, phiên bản firmware, IP, cường độ Wi-Fi, thời gian chạy và bộ nhớ trống. |
| Máy tính ↔ CAM | HTTP 80 và 81 | `GET /capture` trả ảnh JPEG theo yêu cầu. `GET /stream` trên cổng 81 truyền video MJPEG. Nhiều người xem trên Studio dùng chung một luồng từ CAM. |
| Máy tính ↔ AC | HTTP 80 | `POST /action` đưa lệnh vào hàng đợi. Server gọi `GET /status` khoảng 250 ms một lần khi chạy lệnh hoặc 350 ms khi có người xem và máy đang rảnh. AC trả vị trí mâm, trạng thái nắp, khoảng cách, cân nặng và nguyên nhân reset. |
| Studio ↔ máy tính | HTTP 8000 | Studio gửi lệnh chụp và bật tắt Auto qua REST. `/api/v1/camera/stream` truyền MJPEG. `/api/v1/events` truyền kết quả và trạng thái qua SSE, kèm tín hiệu duy trì kết nối sau 5 giây không có sự kiện. |

### Khi nào một lượt được ghi vào lịch sử?

Ví dụ sau dùng mã giả định để theo dõi một lệnh đến ngăn 3 từ `POST /action` đến `GET /status`. Với firmware cũ chưa có `boot_id`, server nhận biết AC khởi động lại khi thời gian chạy giảm.

**Lệnh gửi tới AC**

```json
{"bin":3,"label":"other","name":"Rác khác"}
```

**Phản hồi HTTP 202**

```json
{"job_id":"a1b2c3d4","boot_id":"deaf1234"}
```

**Một số trường trong phản hồi trạng thái sau đó**

```json
{"job_id":"a1b2c3d4","boot_id":"deaf1234","job_done":true,"step":"idle","position":1}
```

HTTP 202 cho biết AC đã nhận lệnh. Server chỉ ghi lịch sử khi `GET /status` xác nhận đúng lệnh đã hoàn tất trong cùng lần khởi động. Nếu mạng chập chờn, server tiếp tục chờ. Nếu AC khởi động lại, mất phản hồi nhận lệnh hoặc hết thời gian chờ (mặc định 30 giây), server tắt Auto và không gửi lại lệnh. Hãy kiểm tra mâm trước khi chạy tiếp.

[Giao thức thiết bị](shared/device-api.md) · [Đồng bộ Wi-Fi](firmware/tn_common/wifi_sync.c) · [Theo dõi lệnh](server/services/orchestrator.py)

## Dữ liệu và kết quả

### Bộ dữ liệu có bao nhiêu ảnh?

Bốn danh sách dữ liệu cục bộ chứa **5.528 ảnh khác nhau**. Giai đoạn 2 dùng lại một phần dữ liệu giai đoạn 1. Mỗi giai đoạn tính 330 ảnh camera hai lần để tăng trọng số khi huấn luyện. Số khung dưới đây được đếm một lần trên mỗi ảnh.

| Tập dữ liệu | Lượt ảnh | Ảnh khác nhau | Khung gán nhãn |
|---|---:|---:|---:|
| Huấn luyện 1 | 4860 | 4530 | 4922 |
| Huấn luyện 2 | 1883 | 1553 | 1767 |
| Đánh giá camera | 98 | 98 | 98 |
| Đánh giá hỗn hợp | 998 | 998 | 1064 |

Tập hỗn hợp gồm 900 ảnh từ bộ dữ liệu nền và 98 ảnh camera. So sánh SHA-256 không phát hiện tệp ảnh trùng nội dung giữa hai nhóm huấn luyện và đánh giá. Ảnh chụp cùng một vật ở góc khác vẫn có thể xuất hiện ở cả hai nhóm.

### Phân bố ảnh theo lớp

| Lớp | Ảnh huấn luyện | Ảnh đánh giá | Tổng |
|---|---:|---:|---:|
| Pin | 738 | 163 | 901 |
| Điện tử | 754 | 166 | 920 |
| Khẩu trang | 732 | 158 | 890 |
| Kim loại | 770 | 170 | 940 |
| Giấy | 776 | 172 | 948 |
| Nhựa | 760 | 170 | 930 |

Mỗi ảnh được tính một lần cho từng lớp có mặt trong ảnh. Một ảnh đánh giá chứa hai lớp nên tổng theo lớp là 5.529 trên 5.528 ảnh riêng biệt.

Biểu đồ gốc của YOLO ở góc trên bên trái đếm số đối tượng đã gắn nhãn trong giai đoạn huấn luyện đầu tiên, gồm cả mẫu lặp. Ba ô còn lại cho thấy kích thước và vị trí của các khung.

![YOLO stage 1 class distribution and bounding box statistics](docs/stage1-labels.jpg)

### Kết quả của mô hình đang dùng

| Tập đánh giá | Ảnh | Precision | Recall | mAP50 | mAP50–95 |
|---|---:|---:|---:|---:|---:|
| Camera | 98 | 94,20% | 87,26% | 95,55% | 75,52% |
| Hỗn hợp | 998 | 94,79% | 94,48% | 96,54% | 82,75% |

Precision cho biết trong số các dự đoán có bao nhiêu dự đoán đúng. Recall cho biết mô hình tìm được bao nhiêu vật đã gắn nhãn. mAP50 đánh giá ở ngưỡng chồng lấp khung 50%, còn mAP50–95 lấy trung bình qua nhiều ngưỡng từ 50% đến 95%. Các chỉ số này đánh giá riêng mô hình nhận diện.

### Ma trận nhầm lẫn

Heatmap lấy từ [lần huấn luyện YOLO đã lưu](yolo_detect_new/results/results.csv). Đọc từ trên xuống theo từng cột để xem mô hình dự đoán gì cho mỗi lớp thực tế. Hàng background biểu thị vật bị bỏ sót. Cột background biểu thị dự đoán không khớp với vật đã gắn nhãn.

![Normalized YOLO confusion matrix with true classes in columns and predicted classes in rows](yolo_detect_new/results/confusion_matrix_normalized.png)

[Xem số lượt phát hiện trong từng ô](yolo_detect_new/results/confusion_matrix.png)

### Mô hình thường nhầm lớp nào?

Khi chạy lại [329 ảnh trong kho mã nguồn](data/dataset/labeled/images), mỗi ảnh có một vật, mô hình nhận đúng lớp ở **310 ảnh**. Trong số này, **299 ảnh** có khung đạt IoU từ 0,50. Có 12 ảnh nhầm lớp, 11 ảnh đúng lớp nhưng lệch khung và 7 ảnh không có dự đoán. Bộ ảnh này có thể trùng dữ liệu huấn luyện nên chỉ dùng để kiểm tra lại kết quả của server.

| Lớp | Ảnh | Đúng lớp | Đúng lớp và khung | Tỷ lệ đạt cả hai |
|---|---:|---:|---:|---:|
| Pin | 44 | 44 | 43 | 97,73% |
| Điện tử | 50 | 50 | 47 | 94,00% |
| Khẩu trang | 40 | 36 | 36 | 90,00% |
| Kim loại | 35 | 26 | 22 | 62,86% |
| Giấy | 100 | 100 | 100 | 100,00% |
| Nhựa | 60 | 54 | 51 | 85,00% |
| **Tổng** | 329 | 310 | 299 | 90,88% |

Mô hình nhầm 4 khẩu trang thành nhựa và bỏ sót 5 trong 35 ảnh kim loại. Kim loại cũng có tỷ lệ đạt cả lớp và khung thấp nhất.

### Thời gian nhận diện

| Phép đo | Kết quả |
|---|---:|
| Trung vị mỗi ảnh | 22,35 ms |
| Phân vị 95 | 33,06 ms |

Thời gian chỉ tính một lần gọi bộ phát hiện sau 5 lượt làm nóng. Chu kỳ phân loại còn gồm chụp ảnh, truyền dữ liệu, bỏ phiếu và chuyển động cơ khí.

[Chi tiết phép đo](docs/detector-replay.json) · [Kết quả đánh giá](docs/split-evaluation.json) · [Cách chạy lại](README.md#reproduce-the-results)

## Kiểm thử hệ thống

Nếu AC khởi động lại giữa lượt, server dừng chờ, tắt Auto và không gửi lại lệnh. Xem **Thiết bị → Lần khởi động gần nhất** để biết nguyên nhân do AC báo. Nếu mâm dừng ở ngăn khác hoặc mất vị trí, dùng nút nhích mâm để căn đúng ngăn 1 rồi mới bấm **Đặt làm Home**. Trong lúc chờ căn mâm, AC khóa lệnh phân loại và quay đến ngăn.

Cả 168 bài kiểm thử Python và trình duyệt đều đạt. Một bài kiểm tra đủ 7.776 chuỗi gồm 5 khung hình từ 6 tình huống đầu vào. Chrome kiểm tra cả hai ngôn ngữ, 12 nút thử nhanh, bố cục di động và cập nhật đơn giá giữa các tab. Các bài kiểm thử còn kiểm tra việc từ chối đơn giá sai, bỏ qua báo cáo không khớp với model và cảnh báo khi AC khởi động lại.

Bốn chương trình kiểm thử C đều đạt và cả hai firmware đã biên dịch với ESP-IDF 5.4.4. Chưa thử trên mạch thật. Khi ngăn 2 dừng giữa chừng, kiểm tra trạng thái chờ cân trước khi kết luận mất mạng. Cần đối chiếu nhật ký server, RSSI, thời gian chạy và nguyên nhân reset của AC trong cùng lượt để xác định lỗi.

[Quy trình kiểm thử](README.md#verification) · [Giao thức thiết bị](shared/device-api.md) · [Giấy phép MIT](LICENSE)
