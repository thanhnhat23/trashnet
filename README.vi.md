<p align="center"><img src="docs/trashnet.svg" width="84" height="84" alt="Logo TrashNet"></p>
<h1 align="center">TrashNet</h1>
<p align="center">Mô hình thùng rác tự động để bàn dành cho sinh viên và nhóm nghiên cứu thử nghiệm phân loại rác tại nguồn.</p>
<p align="center"><a href="README.md">English · Full setup and benchmarks</a></p>

## TrashNet giải quyết vấn đề gì?

Khi bỏ rác vào thùng nhiều ngăn, mỗi người phải tự nhận biết loại rác và chọn đúng ngăn. Nếu bỏ nhầm, người thu gom phải tách lại phần rác đã lẫn vào nhau. TrashNet tự động hóa khâu này. Người dùng đặt từng món lên khay, máy nhận diện, chọn ngăn và đưa món đó vào ngăn tương ứng.

Với nhóm phát triển, khó khăn tiếp theo là tìm nguyên nhân khi rác rơi sai ngăn. Mô hình nhận diện sai, phần mềm chọn sai ngăn hay cơ cấu quay lệch? TrashNet hiển thị ảnh chụp, dự đoán, ngăn đã chọn và trạng thái cơ cấu để nhóm có thể kiểm tra từng bước.

| Ảnh khác nhau trong bộ dữ liệu | Lớp nhận diện | Ngăn chứa | mAP50 trên 98 ảnh camera | Kiểm thử phần mềm |
|---:|---:|---:|---:|---:|
| 5.528 | 6 | 4 | 95,55% | 162/162 đạt |

## Hệ thống hoạt động như thế nào?

Trong cấu hình tiêu chuẩn, **ESP32-CAM** gửi ảnh đến máy chủ **FastAPI** chạy trên máy tính trong mạng nội bộ. **YOLO** nhận diện 6 loại rác. Máy chủ chọn một trong 4 ngăn, kiểm tra lại vật trên khay rồi gửi lệnh cho **ESP32 điều khiển**. Mạch này vận hành mâm xoay, cơ cấu hất và nắp, đồng thời gửi trạng thái cùng số đo cảm biến về máy chủ.

![Luồng ảnh từ CAM đến máy tính, lệnh tới actuator và phản hồi về Studio](docs/system.svg)

## Chức năng chính

- **Phân loại rác** theo từng lượt hoặc tự động. Người vận hành có thể xem trực tiếp khi nào máy chọn ngăn hoặc giữ vật trên khay.
- **Giám sát phần cứng** qua trạng thái kết nối, khối lượng ở ngăn 2 và mức đầy ở ngăn 3. Người vận hành có thể căn mâm và hiệu chuẩn cân trên web.
- **Đánh giá kết quả** bằng cách đối chiếu ảnh với dự đoán, xem số lượt theo ngày và xuất lịch sử ra CSV.
- **Cải thiện mô hình** bằng cách thu ảnh và gắn nhãn trong [Collector](server/collect_app.py), rà lại mẫu chưa chắc chắn và [huấn luyện lại](run_train.bat).

## TrashNet Studio

Giao diện web song ngữ tập hợp các chức năng điều khiển và theo dõi. Dự án còn có [mã nguồn ứng dụng Flutter](mobile/lib) với hai chế độ kết nối máy chủ và chạy độc lập.

![Studio nhận ra viên pin, hiển thị điểm từng ngăn và trạng thái thiết bị](docs/studio-live.png)

**Lượt vừa cân** cho biết khối lượng tăng thêm trong một lần phân loại. **Giá trị hiện tại trong thùng** tính theo số cân thực tế ở ngăn 2. Trong ảnh, viên pin nặng 24 g, tương đương 48 đ. Cả thùng đang chứa 144 g, tương đương 288 đ với đơn giá 2.000 đ/kg. Lấy hết vật ra thì số đo trực tiếp về 0 g và 0 đ.

Trên **Live**, hai cảm biến và cân nằm cùng hàng dưới nút **Chụp khay trống**. Web hiển thị 0 khi cân báo âm hoặc lệch không quá 2 g so với điểm 0. Dấu gạch ngang cho biết chưa có số đo. Mở **Chi tiết AI** để xem điểm từng lớp và thời gian xử lý.

**Lịch sử** lưu ảnh, lớp gốc và ngăn đích để tra cứu hoặc tải CSV. **Thống kê** cộng khối lượng và giá trị của từng lượt đã cân theo đơn giá tại thời điểm đó. Đổi giá trong **Thiết bị** chỉ cập nhật giá trị hiện tại và các lượt sau. **Cài đặt** cho phép chỉnh ngưỡng và lưu mẫu cần xem lại.

![Sáu ảnh phân loại trong Lịch sử](docs/studio-history.png)

*Mô hình nhận diện sáu vật trong ảnh lưu sẵn. Luồng camera, số đo cân và phản hồi của động cơ được mô phỏng.*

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

Cả 162 bài kiểm thử Python và trình duyệt đều đạt. Một bài kiểm tra đủ 7.776 cách sắp xếp 5 khung hình từ 6 tình huống đầu vào. Các bài kiểm tra cân xác nhận rằng lấy vật ra hoặc đổi đơn giá không làm thay đổi tổng đã lưu. Chrome kiểm tra cả hai ngôn ngữ, vị trí cảm biến, kết quả dài, mất tín hiệu và cảnh báo khi AC khởi động lại.

Bốn chương trình kiểm thử C đều đạt và cả hai firmware đã biên dịch với ESP-IDF 5.4.4. Chưa thử trên mạch thật. Khi ngăn 2 dừng giữa chừng, kiểm tra trạng thái chờ cân trước khi kết luận mất mạng. Cần đối chiếu nhật ký server, RSSI, thời gian chạy và nguyên nhân reset của AC trong cùng lượt để xác định lỗi.

[Quy trình kiểm thử](README.md#verification) · [Giao thức thiết bị](shared/device-api.md) · [Giấy phép MIT](LICENSE)
