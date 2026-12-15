# Kiểm toán mô hình AI và thực nghiệm

Ngày kiểm tra: 26/11/2026. Phạm vi chính: kiểm tra tĩnh mã nguồn, cấu hình, notebook JSON và output đã lưu, metadata/log/report nhỏ; kiểm tra kích thước và SHA-256 bốn checkpoint triển khai. Tác nhân inventory không inference hoặc deserialize checkpoint. Root coordinator thực hiện riêng hai tiny CPU smoke bằng `weights_only=True` và strict state loading cho NAFNet selected/VietOCR deployed; chi tiết ở mục7. **Không train, không thực thi notebook, không unrestricted pickle load, không cài thư viện, không thay checkpoint/dataset.** Metric nghiên cứu bên dưới lấy từ artifact đã lưu; hai smoke mới chỉ kiểm tra nạp model và tensor plumbing, không đo accuracy.

## 1. Kết luận và mức độ bằng chứng

Hai tài sản nghiên cứu cốt lõi tồn tại và cần được kế thừa: NAFNet M4 cho restoration và VietOCR cho recognition. Demo hiện mặc định dùng M4 đã fine-tune trên DocLayNet (`m4d`) và VietOCR có trọng số tốt nhất kế thừa Stage 3, dù thư mục đích mang tên `esp32_stage4`. Không có bằng chứng rằng Stage 4 tạo được trọng số tốt hơn. Root coordinator đã xác minh hai model nạp và chạy được fixture CPU rất nhỏ bằng safe loader; xem mục7, không coi đây là đánh giá độ chính xác. Recognition, detection, layout, table structure và reconstruction là các nhiệm vụ khác nhau; chất lượng nhận dạng crop không chứng minh chất lượng toàn trang.

| Thành phần | Quan sát được | Chưa chứng minh |
| --- | --- | --- |
| NAFNet M4 gốc | Source kiến trúc, config 6.816.611 params, checkpoint, lịch sử eval | Khả năng bảo toàn mọi nét/dấu trên tài liệu mới |
| M4 + DocLayNet | Checkpoint local khớp SHA metadata; validation tốt hơn về PSNR/SSIM | Không có local report test DocLayNet/candidate OCR regression đã chạy được tìm thấy trong phạm vi kiểm tra |
| VietOCR triển khai | Config VGG19-BN + Transformer, hash khớp Stage 3; saved crop metrics đầy đủ | CER/WER end-to-end sau detection/dewarp/enhancement/layout |
| Stage 4 long-line | Log hai epoch và baseline selection | Không đạt cải thiện validation; không được gọi là model Stage 4 mới thành công |
| Các notebook Colab mới | Workflow, guardrails, source cells | Hầu hết không có execution count/output, không phải bằng chứng đã chạy |

Dẫn chứng chính: [demo_app.py](../../src/demo_app.py) dòng 32–35, 64–70, 154, 212; [deployed_vietocr.py](../../src/deployed_vietocr.py) dòng 10–11, 24–43; [DEPLOYMENT.md](../../models/retrain/m4_doclaynet_selected/DEPLOYMENT.md); [DOWNLOAD_NOTES.md](../../models/ocr/esp32_stage4/DOWNLOAD_NOTES.md).

## 2. NAFNet M4: kiến trúc thực tế và lineage

`M4` là tên run/điều kiện thực nghiệm (`m4_nafnet_all`), không phải suy diễn rằng mạng có bốn block. [restore_model.py](../../src/restore_model.py) dòng 32–94 định nghĩa NAFNet dạng encoder–decoder residual: RGB vào/ra, width 32; encoder blocks `(1,1,1,2)`, middle 2, decoder `(1,1,1,1)`; bốn downsample convolution stride 2, upsample bằng convolution + PixelShuffle; skip cộng. NAFBlock gồm LayerNorm theo channel, pointwise convolution, depthwise convolution, SimpleGate nhân hai nửa channel, simplified channel attention với global average pooling, FFN và beta/gamma residual khởi tạo 0. Không tự thay bằng kiến trúc NAFNet khác từ upstream. Số tham số 6.816.611 trong phần kiểm tra tĩnh lấy từ config/report đã lưu; root coordinator sau đó khởi tạo và strict-load model trong tiny CPU smoke, xác nhận lại cùng số tham số (mục7).

Mạng tự replicate-pad về bội số 16 rồi crop về H×W ban đầu. Đây là restoration giữ kích thước, không phải mạng super-resolution thay đổi hệ số. BGR uint8 OpenCV được đảo RGB, chuyển float `[0,1]`, CHW, thêm batch thành `1×3×H×W`; đầu ra clamp `[0,1]`, đổi BGR uint8. Xem `restore_model.py` dòng 78–94, 161–208. Tiling có weighted overlap nhưng pooling toàn cục khiến kết quả có thể khác full page; [eval_sets.py](../../src/eval_sets.py) dòng 57–59 cảnh báo vấn đề này. Không trộn số đo full-page với tiled inference mà không ghi chế độ.

Lineage có bằng chứng:

1. M4 gốc: [config.json](../../models/retrain/m4_nafnet_all/config.json) chỉ rõ RealDAE + ESP32, NAFNet width 32, 8.000 iterations, batch 16, crop 192, LR `1e-3`, warmup 500, SSIM weight 0,2, synth probability 0,5, seed 0, L4; AMP khai báo bf16.
2. Run DocLayNet khởi tạo từ `nafnet_m4_best.pt` hash `b9ff6d2a…` chính là hash local M4 gốc. [run_spec.json](../../models/retrain/m4_doclaynet_selected/run_spec.json) và [config.json](../../models/retrain/m4_doclaynet_selected/config.json) ghi width 32, 2.000 iterations, batch 8, crop 128, LR `3e-5`, warmup 100, eval mỗi 250, workers 0, seed 33, synthetic/edge/OCR loss đều 0.
3. [validation_selection.json](../../models/retrain/m4_doclaynet_selected/validation_selection.json) chọn seed có validation PSNR cao nhất ở LR đã chọn; ba seed 11/22/33. Không gọi đây là lựa chọn trên test (`test_split_used=false`).

**Conflict cấu hình/runtime:** config artifact DocLayNet ghi GPU Tesla T4 và `amp_dtype=torch.bfloat16`. Notebook source hiện tại chọn bf16 khi `is_bf16_supported`, ngược lại fp16; trainer cũng fallback. Không có run log/runtime capture đủ để giải thích cặp T4/bf16. Ghi nhận metadata conflict, không khẳng định run hiện có đã chạy đúng fallback của source hiện tại. Source bundle hash được lưu nhưng chưa đối chiếu nội dung từng file trong bundle với `src/` đang dùng.

## 3. Loss, optimizer và checkpoint restoration

[train_restore.py](../../src/train_restore.py) dòng 390–394, 440–454: AdamW, betas `(0.9,0.9)`, weight decay `1e-4`; warmup nhân cosine LR; loss chính `L1 + 0.2*(1-SSIM)`; gradient clip norm 0,5. Source có các tùy chọn Sobel edge loss, paper tint, clean identity, frozen VietOCR CNN feature loss; **các tùy chọn đó không được bật ở selected DocLayNet run**, nên không mô tả selected model là OCR-aware loss training. SSIM dùng grayscale Gaussian window 11 sigma 1,5; PSNR dùng RGB MSE, xem `restore_model.py` dòng 144–160. Metric này không tương đương mọi thư viện SSIM chuẩn khác.

Source hiện tại hỗ trợ atomic save, snapshot theo step, `last.pt`, `best.pt`, model/optimizer/scheduler/scaler/RNG/config, kiểm tra arch/width/config khi resume. Tuy nhiên `PairStream` dùng RNG riêng theo `[seed, worker_id, start_iter]`; state iterator/prefetch của worker không được chụp. Trainer tự cảnh báo resume có thể đổi luồng mẫu (`train_restore.py` dòng 203, 418). `cudnn.benchmark=True` và không khóa deterministic algorithms; seed không đồng nghĩa bitwise reproducibility. Best checkpoint triển khai chỉ cần trọng số và metric; **không thay thế full resumable state**. Local `m4_doclaynet_selected` không có `last.pt`/optimizer state; resume run đó cần artifact Drive hợp lệ.

Hàm load restoration tại `restore_model.py` dòng 138 và resume loader tại `train_restore.py` dòng 95/101 dùng `weights_only=False`. Đây là risk tại trust boundary nếu cho phép checkpoint lạ; audit không gọi các hàm này và không deserialize binary. Deploy chọn checkpoint local cụ thể và `m4d` có hash guard, nhưng chưa có registry/manifest hợp đồng chung cho toàn bộ model.

## 4. VietOCR: kiến trúc, preprocessing, decoder và lineage

[config_stage3_inference.yml](../../models/ocr/esp32_stage4/config_stage3_inference.yml) lưu `backbone=vgg19_bn`, CNN hidden 256, `seq_modeling=transformer`, `d_model=256`, nhead 8, encoder 6, decoder 6, FFN 2048, dropout 0,1, max positional sequence 1024; vocabulary gồm chữ Việt có dấu, Latin, số, punctuation và khoảng trắng. Không có bằng chứng thay vocabulary ở Stage 3/4. Đây là recognizer cấp dòng/crop, không tự tạo text boxes hoặc layout/table.

[deployed_vietocr.py](../../src/deployed_vietocr.py) dòng 24–64: yêu cầu đủ checkpoint/config/metrics; hash checkpoint phải khớp `best_validation_metrics.json`; CNN pretrained tắt, không tự download fallback. Dùng config Stage 3 rộng tối đa 768, cao 32, min width 32; RGB float32 CHW, bucket theo width để batch; greedy translate (`beamsearch=false`), max decode 128, vocab batch decode. Đọc source thư viện local `vietocr/tool/translate.py` xác nhận resize theo tỉ lệ, width làm tròn lên bội 10 rồi clamp; PIL LANCZOS, `/255`, không ImageNet mean/std. Decoder autoregressive dừng EOS/giới hạn; max positional length 1024 không có nghĩa ứng dụng giải mã 1024 ký tự. Confidence trả từ translate hiện bị bỏ qua, nên chưa có confidence calibration/review gate.

Lineage nguồn/metadata (mức chứng minh khác nhau):

- `checkpoints/vietocr_ft_raw/best.pth` → VieBookRead initial run. Notebook 02 VieBookRead có saved output xác minh initial SHA `e16cf2e56c4b47db25d29b1e720a8de87430813d302bd95f04a9a6de70a6a176`.
- VieBookRead initial best local epoch 8: CER validation 0,1796382 trên 108 dòng, [best_validation_metrics.json](../../dataset/trained_vietocr/viebookread_ft_from_vietocr_ft_raw_v1/best_validation_metrics.json). Đây là validation pseudo-GT, không test.
- Notebook tiếp tục VieBookRead rồi V17 source yêu cầu `viebookread_cont_from_epoch008_v1`, best epoch 2, expected CER `0.1745898190997055`. [V17 notebook](../../notebooks/vietocr_retrain_vi-ocr-rec-v17-dataset/01_VietOCR_continue_V17_Colab.ipynb) dòng 75–106. Đây là expectation trong code; local không có toàn bộ checkpoint/log của chặng tiếp tục này để xác minh hoàn chỉnh.
- V17 Stage 2 → ESP32 Stage 3 → Stage 4 là lineage được source notebook và metadata ghi. Stage 4 [run_metadata.json](../../models/ocr/esp32_stage4/run_metadata.json) dòng 5–7, 23–26 ghi source Stage 3 hash `69f688…`, chọn epoch 0/cumulative epoch 20. Đã xác minh hash file local trùng; chưa tái chạy toàn bộ training chain.

Stage 4 cấu hình batch 4, 6 epoch tối đa, LR `5e-7`, patience 2, seed 42, width1408, decode160, chọn trung bình CER validation toàn tập và nhóm dài ≥100. Source notebook cell12/14 dùng AdamW betas `(0.9,0.98)`, eps `1e-9`, OneCycleLR pct_start0,1, label smoothing0,1, grad clip1,0; không thấy AMP trong vòng này. Hai dòng [epoch_metrics.jsonl](../../models/ocr/esp32_stage4/epoch_metrics.jsonl) ghi validation aggregate CER 0,356938 và 0,357167, đều tệ hơn baseline0,295847; selected checkpoint vẫn inherited epoch0. Tăng width trong config không thể được gọi là cải thiện nếu bằng chứng ngược lại.

## 5. Inventory checkpoint và tính toàn vẹn

Đọc byte tuần tự để SHA-256, không deserialize. Cả bốn file sau có thực:

| File local | Bytes | SHA-256 đo tại audit |
| --- | ---: | --- |
| `models/retrain/m4_nafnet_all/best.pt` | 27.326.783 | `b9ff6d2a1a6e971ac249a7d228a9e1b582344ae36a742f4f3c5c9597e54ad19b` |
| `models/retrain/m4_doclaynet_selected/best.pt` | 27.340.371 | `f29d7f9174352330d2fab23b398250a5a6234048d94ddac5975e166eebc84efc` |
| `models/ocr/esp32_stage4/best_vietocr.pth` | 151.793.179 | `69f688e2194996fc0408ebc57d9d3510ffd1ab17035909602f25824c805c736b` |
| `models/ocr/esp32_stage4/checkpoints/epoch_002.pth` | 151.793.179 | `f29072afc2c16491810a0566e972d7cb2ac8f1209b6ebf5827bbc9589dba9a2c` |

**Cập nhật 16/12/2026:** bảng trên là số đo tại thời điểm audit. Dòng `best_vietocr.pth` đã được thay bằng bản tinh chỉnh F03 v3 (lr 5e-5, Colab, chọn theo CER val thật, không dùng test): 151.808.803 byte, SHA-256 `77bc3964343dc83e5321e59a96b07a83fcc51ce66df3c64145d902ab355bd287`; checkpoint cha là `69f688e2…` (giữ cục bộ ở `models/ocr/esp32_stage4/previous_stage4_baseline/`). `configs/research_assets.json` và khóa SHA của app đã cập nhật. CER đầu-cuối trên app (3 trang test khóa, 49 dòng) 0,0586 → 0,0428; đây là tập nhỏ, cùng họ tài liệu với dữ liệu train, nhãn do Claude đọc chưa có người duyệt, nên không phải số độ chính xác độc lập. Quyền sử dụng dữ liệu huấn luyện (VieBookRead AFL/CC-BY-NC mâu thuẫn) vẫn chưa làm rõ: giữ model ở chế độ nghiên cứu/riêng tư.

Phạm vi inventory metadata: `checkpoints/` có 49 file `.pt/.pth`, tổng 3.309.788.831 bytes; `models/` có 4 file, 358.253.512 bytes; `dataset/trained_vietocr/` có 10 file, 1.819.374.285 bytes. Chỉ cộng theo ba root, không cộng nhầm tên khác thành model độc lập. Trong `checkpoints/` còn restore_v1/v2, VietOCR raw/mix/1b, retrain M2/M3/M4/M4L/R0, M4 seed1, retrain2 M5 ablation, retrain3 seeds, các run `_oom_aborted`. Bản `last.pt` thường ~82 MB và best ~27 MB ở NAFNet width32; M4L best108.513.087/last325.570.805. VieBookRead giữ epoch001–008, best và latest state453.235.674 bytes. Không xóa run OOM vì là bằng chứng thực nghiệm. Tác nhân inventory không giải mã tensor/key/optimizer của binary. Root coordinator đã strict-load hai checkpoint triển khai NAFNet selected và VietOCR deployed bằng restricted loader (mục7); binary interior/optimizer của những checkpoint còn lại chưa được kiểm tra và là **UNVERIFIED** khi không có sidecar.

[download_manifest.json](../../models/ocr/esp32_stage4/download_manifest.json) lưu Drive file IDs/sizes/hashes và ngày tải. Hash local khớp sidecar quan trọng nhưng không thay thế hash remote: audit không download remote model để đối chiếu. Root coordinator xác minh Drive metadata có `model/nafnet_m4_best.pt`27.326.783 bytes và selection JSON khớp bản local; đây là metadata/listing, không remote binary verification.

## 6. Kết quả có thể trích dẫn và giới hạn

| Artifact/giao thức | Kết quả đã lưu | Giới hạn bắt buộc nêu |
| --- | --- | --- |
| M4 gốc RealDAE test150 ảnh | PSNR26,4786; SSIM0,9678; LPIPS0,0502; CUDA0,1084s/ảnh | Historical hardware/run, không suy ra latency sản phẩm |
| M4 gốc DocAligner130 ảnh | PSNR20,16; SSIM0,863; CPU1,7s/ảnh | Tài liệu đã align; metric không trực tiếp so công bố |
| M4 DocLayNet validation | PSNR20,7573 vs18,6293; SSIM0,8377 vs0,8061; LPIPS0,2946 vs0,2929 | **LPIPS tệ hơn**, `meets_all_targets=false`; selection/validation, chưa phải test |
| VietOCR Stage3 width768/decode128, ESP32 test | CER0,120805; WER0,211684; exact line0,300736, 951 crops/317 lines | Aggregate gồm scan+esp_raw+esp_1a, không phải 951 nguồn độc lập hoặc camera-only |
| Cùng model, camera variants | esp_raw CER0,150903; esp_1a0,149768; scan0,061745 | Scan làm aggregate đẹp hơn; phải báo từng variant |
| Cùng trọng số, width1408/decode160 | CER0,241163 | Đây là selected epoch0 với preprocessing rộng, không phải epoch002 được chọn |
| V17 retention | CER0,045529 trên631 dòng | Validation V17 đã dùng chọn model trước đó, không independent test |
| Long lines >120 | CER0,219217 ở Stage3/128; 10 logical lines | N nhỏ, không đủ claim tổng quát dòng dài |

Nguồn: [M4 RealDAE report](../../reports/results/retrain/m4_nafnet_all__realdae.json) dòng 9–16; [DocAligner summary](../../reports/results/docaligner/SUMMARY.md); [selection](../../models/retrain/m4_doclaynet_selected/validation_selection.json) dòng 2–29; [longline metrics](../../models/ocr/esp32_stage4/results/longline_stage3_stage4_metrics.json) dòng 27–74, 118, 142, 418 trở đi. `1-CER` không phải document accuracy; exact-line chỉ khoảng30,1% ở aggregate. Không có cơ sở kết luận sản phẩm đạt90%.

[ESP32 historical enhancement summary](../../reports/results/esp32_cer/SUMMARY.md) cho pretrained VietOCR cố định trên317 crop sau restore toàn trang: raw CER21,0%, M4 gốc13,7%, scan2,8%; lỗi dấu tăng theo khoảng CER và CER bỏ dấu. Không so trực tiếp với model VietOCR Stage3 đã fine-tune hoặc coi đây là chứng minh selected `m4d`+deployed OCR. Khác model, preprocessing, label normalization có thể làm số khác nhau.

**Test contamination rõ ràng ở nhánh đối chứng Paddle:** [M1 config](../../text-recognize/output/M1_clean_scratch/config.yml), [M2 config](../../text-recognize/output/M2_multitier_scratch/config.yml), [M3 config](../../text-recognize/output/M3_multitier_pretrained/config.yml) dòng103–105 đặt Eval vào `test_scan.txt` + `test_esp.txt`; [ocr_pbl.ipynb](../../text-recognize/ocr_pbl.ipynb) dòng522/534,664 và saved output838 ghi save best_accuracy trong training rồi benchmark lại chính các tập này. Đây là dùng test cho đánh giá/chọn checkpoint, **không phải bằng chứng test ảnh đã đi qua gradient train**. Benchmark [empirical_benchmark_all_models.json](../../text-recognize/reports/empirical_benchmark_all_models.json) không còn independent test. Không gán lỗi này sang core VietOCR/NAFNet khi chưa có bằng chứng.

## 7. Colab Free, reproducibility và công việc tiếp theo

Notebook NAFNet mới được thiết kế một GPU runtime, workers0, lazy image decode, crop128/batch8, bf16/fp16 fallback, Drive sync kiểm tra byte size, run signature/source/base hashes. Đây là mức sẵn sàng tốt cho thử nghiệm Colab Free khi GPU được cấp, **không bảo đảm quota/GPU/RAM hoặc hoàn tất session**. Full-page test có VRAM peak khác training crop, nên cần measurement sau phê duyệt chạy. Stage4 width1408/batch4 không dùng AMP; notebook đề nghị giảm batch và đổi RUN_ID nếu OOM. Có run OOM thật trong lịch sử checkpoint, không được bỏ qua khi ước lượng tài nguyên.

VieBookRead prep saved output đã tải năm archive parts ~23,36 GiB và chỉ giữ250 pages; dữ liệu nén lớn dù MAX_PAGES nhỏ. NAFNet README ước lượng3 GB temporary disk. Drive path/IDs được hardcode theo tài khoản; mounted MyDrive, quyền dataset gated, model/config validation packs và credentials phải sẵn. Notebook VieBookRead02 có markdown path `PBL6_VieBookRead` nhưng saved output/config thực dùng `PBL6/vietocr_scan/datasets`; cần hợp nhất hướng dẫn với source trước chạy. Dependency `%pip` nhiều khoảng version rộng và `--no-deps` VietOCR; saved output VieBookRead02 cell2 có pip resolver conflicts. Không coi import thành công là environment lock. Các notebook NAFNet mới/Stage3/Stage4/V17 không có saved execution output; VieBookRead01/02 và PBL6_Ket_qua có output nên chỉ các phần đó cung cấp run evidence trực tiếp.

Ưu tiên: (1) đóng băng registry sidecar cho hai checkpoint/hash/config/preprocessing đã xác minh; (2) bổ sung source/environment lock và provenance cho các chặng VBR continuation/V17/Stage3; (3) đánh giá paired m4d vs M4 gốc với cùng deployed VietOCR trên holdout đã khóa và GT kiểm tra; (4) đánh giá end-to-end detector→recognizer, báo coverage và lỗi dấu/dòng dài; (5) xử lý adaptive test reuse bằng holdout mới; (6) chỉ quyết định fine-tune sau khi có lỗi và mục tiêu metric, không thay hai tài sản cốt lõi.

Root coordinator báo môi trường local CPU-only; 7 imports và AST76 file PASS. Sau kiểm tra tĩnh, root chạy tiny CPU smoke an toàn: NAFNet selected được `torch.load(weights_only=True)` và strict-load đủ keys, 6.816.611 params, fixture BGR32×64 → uint8 32×64×3, finite, 0,281s; VietOCR qua DeployedVietOCR CPU, hash/strict-load thành công, 37.650.217 params, ảnh trắng RGB128×32 → một string dài3, 9,076s. Đây chỉ xác minh nạp model và tensor plumbing trên fixture rất nhỏ; không lưu/nêu predicted text, không accuracy claim hoặc latency trang. Full-page thực, CUDA/GPU và E2E vẫn **UNVERIFIED**. Root không dùng legacy unsafe loader. Ghi nhận warning pkg_resources của gdown và Transformer nested tensor. Audit agent chỉ tạo hai báo cáo được phân công, không sửa hệ thống.
