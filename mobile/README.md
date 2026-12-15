# docscan — ứng dụng quét tài liệu (F03)

Chụp hoặc chọn một ảnh, chỉnh góc và mép cong rồi chọn **Xử lý**. App gửi ảnh đã chuẩn hướng EXIF, chưa cắt, kèm góc, viền và góc xoay do người dùng chọn tới máy chủ F03. Máy chủ có thể chạy CPU. Chỉ VietOCR đọc chữ.

Trong **Kết quả**, chạm một dòng trong **Văn bản** hoặc **Chi tiết** để xem vùng tương ứng trên **Ảnh gốc**. Trường `bbox` dùng pixel của trang đã nắn. Lớp vẽ dùng `source_polygon` trên ảnh tải lên, chỉ khi kích thước khớp. Nếu máy chủ cũ thiếu ánh xạ, app thông báo và bỏ qua khung tương ứng.

- **Lưu tài liệu** giữ ảnh, dữ liệu dòng, Word và các định dạng đã tạo trong thư mục riêng của app. Vào **Đã lưu** để tìm, mở ngoại tuyến, đổi tên hoặc xóa. Có thể nhấn giữ để xóa bản bị hỏng sau khi xác nhận. Gỡ app sẽ mất dữ liệu riêng.
- **Xuất tệp** mở trình chọn nơi lưu của Android. Word và Markdown chứa nội dung trích xuất. Ảnh PNG, JPG và PDF scan dùng NAFNet M4. Tệp đã xuất ra ngoài được giữ khi xóa tài liệu trong app.
- Nếu chưa lưu tài liệu, bản tạm được dọn khi đóng màn kết quả. Khi bản xử lý trên máy chủ hết hạn sau 24 giờ, các bản đã lưu vẫn dùng được. Để tạo định dạng chưa lưu, app hỏi trước khi gửi lại ảnh gốc.

Đặc tả nằm trong `specs/003-scan-to-word/`.

## Chạy app

```powershell
flutter run --no-pub --dart-define=SCAN_API_BASE=https://<may-chu>/api/v1
```

Khi chạy trên emulator Android mà không truyền `SCAN_API_BASE`, app dùng địa chỉ mặc định `http://10.0.2.2:8000/api/v1`.

## Test

```powershell
flutter analyze --no-pub
flutter test --no-pub
```

### Kiểm thử với máy chủ thật trên máy phát triển

Chạy F03 trên `127.0.0.1:18749` với thư mục dữ liệu thử riêng. Trong thư mục `mobile`, chạy lệnh sau với một ảnh PNG được phép dùng để kiểm thử. Bài thử đọc ảnh, gọi client thật, tạo năm định dạng, đóng kết nối và mở lại từ thư viện tạm. Không cần thiết bị Android cho bước này.

```powershell
$env:F03_LOOPBACK_PNG = (Resolve-Path '<anh-thu.png>').Path
try {
  flutter test --no-pub test/jobs/loopback_test.dart
} finally {
  Remove-Item Env:F03_LOOPBACK_PNG
}
```

Kiểm tra riêng trên Android với máy ảnh, trình chọn tệp hệ thống, thao tác hủy, thư mục hết dung lượng và khởi động lại khi mất mạng.

### Test OpenCV (`test/crop/corner_detector_test.dart`)

`opencv_dart` 1.x build thư viện native `dartcv` khi build app cho Android/iOS. `flutter test` trên máy tính không có thư viện này. Vì vậy các test OpenCV sẽ **SKIP**, kèm lý do, khi chưa đặt `DARTCV_LIB_PATH`. Các test hình học thuần Dart vẫn luôn chạy.

Cách chạy đủ trên Windows:

1. Tạo một project Flutter tạm có platform Windows, thêm `opencv_dart: 1.4.5`, rồi chạy `flutter build windows`. Bước build sẽ tải OpenCV SDK khoảng 100 MB.
2. Lấy thư mục `build\windows\x64\runner\Release`. Thư mục này chứa `dartcv.dll` và các DLL FFmpeg đi kèm.
3. Chạy test:

```powershell
$env:PATH = "<Release>;$env:PATH"; $env:DARTCV_LIB_PATH = "<Release>\dartcv.dll"; flutter test test/crop/corner_detector_test.dart
```

Fixture của test do `scripts/make_crop_fixtures.py` sinh ra. Script này cũng ghi lại kết quả của `src/dewarp.py:find_page_quad`, nên test kiểm được bản Dart có cho cùng kết quả với bản Python hay không.

### Test trên điện thoại thật (`integration_test/crop_latency_test.dart`)

Test này đo SC-005 (độ trễ cập nhật viền ≤ 0,1 s) và SC-006 (hiện ảnh đã cắt ≤ 1 s sau khi bấm chụp). Nó cần camera thật hướng vào một trang giấy:

```powershell
flutter test integration_test/crop_latency_test.dart -d <device-id>
```

Kết quả in ra dòng `F03_LATENCY {...}`. Chép dòng đó vào `outputs/f03/` làm bằng chứng.
