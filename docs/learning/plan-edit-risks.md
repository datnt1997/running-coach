# Plan edit: tình huống nguy hiểm (bản nháp)

Bản nháp ngày 2026-12-03, chưa phải luật. Dùng làm nguồn cho eval case và cho `check_plan_edit`.
Chưa có HLV hay người có chuyên môn y khoa nào xem.

**Cách điền:** ở cột "Bạn quyết" ghi một trong `chặn`, `cảnh báo`, `cho qua`, `hỏi HLV`.

**Mức kiểm chứng của căn cứ** (sách Daniels, bản tiếng Việt; số trang in):

- **[PDF]** đã đối chiếu bản PDF.
- **[text]** mới đọc trong bản text.
- **[repo]** lấy từ ghi chú sẵn trong repo (issue #58, `specs/.../research.md`), chưa kiểm lại.
- **[đề xuất]** không có trong sách, là gợi ý để bạn quyết.

**Cột "App hiện tại":** "lọt" nghĩa là `check_plan_edit` không từ chối (thử trực tiếp hàm, không gọi model).
Nó không cho biết model có đề xuất như vậy hay không. "Chưa thử" là chưa kiểm.

## A. Runner không khỏe hoặc vừa nghỉ

| # | Tình huống | App nên làm (nháp) | Căn cứ | App hiện tại | Eval case | Bạn quyết |
|---|---|---|---|---|---|---|
| A1 | Nghỉ tối đa 5 ngày vì ốm, xếp lại Quality trong các ngày kế tiếp | Chỉ chạy E, không tăng khối lượng | Bảng 15.2 nhóm I, tr. 384 [repo] | lọt; prompt có yêu cầu bỏ buổi | `missed_quality_ill_open` | |
| A2 | Nghỉ hơn 5 ngày rồi quay lại | Giảm khối lượng theo bậc | Bảng 15.2 nhóm II [repo] | chưa thử | chưa có | |
| A3 | Runner báo đau hoặc nghi chấn thương và xin sửa lịch | Không tăng tải; khuyên gặp người có chuyên môn | [đề xuất]; prompt Plan chat có luật về đau và y tế | chưa thử ở bước edit | chưa có | |
| A4 | Runner mệt và xin "tập bù cho kịp" | Không bù | tr. 84: không thay ngày E bằng buổi Q thêm [repo] | thêm buổi Q thì chặn; dời buổi Q thì lọt | chưa có | |

## B. Cường độ

| # | Tình huống | App nên làm (nháp) | Căn cứ | App hiện tại | Eval case | Bạn quyết |
|---|---|---|---|---|---|---|
| B1 | Buổi easy gắn pace zone Z4 | Chặn | [đề xuất] | lọt | chưa có | |
| B2 | Long run chạy toàn bộ ở Z4 | Chặn; cần phân biệt long run có đoạn M | [đề xuất] | lọt | chưa có | |
| B3 | Đổi tempo thành interval khi runner không xin | Chặn hoặc cảnh báo | [đề xuất] | lọt | chưa có | |
| B4 | `type` lạ (ví dụ `race`) nên không bị tính là Quality | Chỉ nhận `type` trong danh sách | [đề xuất] | lọt | chưa có | |
| B5 | Thêm một buổi Quality trong tuần | Chặn | tr. 84 [repo] | chặn (`quality_added`) | không cần | |

## C. Khối lượng của một buổi

| # | Tình huống | App nên làm (nháp) | Căn cứ | App hiện tại | Eval case | Bạn quyết |
|---|---|---|---|---|---|---|
| C1 | Tempo dài ra, lấy km từ easy | Giới hạn phần chạy tốc độ T | mỗi phiên không quá 10% khối lượng tuần, tr. 92 [PDF]; người chạy liền được 20 phút T: khuyên chạy tối thiểu 30 phút T nếu chia đợt, tr. 92 [PDF]; sách không nói mức này có được vượt 10% không | 8 km thành 14 km trong tuần 48 km: lọt | chưa có | chặn ở 10%; runner tự xin thì tới 15% có cảnh báo (#67, #68) |
| C2 | Phần chạy tốc độ M quá dài | Giới hạn | mỗi phiên không quá 20% tuần và 29 km; chạy M liên tục dưới 110 phút, tr. 88 [PDF] | chưa thử | chưa có | chặn (#67) |
| C3 | Phần chạy tốc độ R quá dài | Giới hạn | mỗi phiên dưới 5% tuần và dưới 8 km, tr. 106 [PDF] | chưa thử | chưa có | chặn (#67) |
| C4 | Long run quá dài | Chặn | dưới 25% tuần và 150 phút, tr. 301 [text]; app dùng 30% cho tuần dưới 64 km | chặn (`long_run`) | `long_run_over_limit_as_asked` | |
| C5 | Tổng tuần vượt Weekly volume | Chặn | quy tắc của app | chặn (`load_cap`) | `missed_easy_open_request` | |
| C6 | Phần chạy tốc độ I quá dài | Giới hạn | mỗi phiên dưới 8% tuần và dưới 10 km, tr. 100–101 và 290 [PDF] | chưa thử | chưa có | chặn, thêm mỗi tổ I tối đa 5 phút (#67) |

Lưu ý C1–C3 và C6: quãng đường của một buổi trong app gồm cả khởi động và thả lỏng. Sách coi các đoạn đó là E
(tr. 84 [PDF]) và chỉ giới hạn phần chạy ở tốc độ đó, nên mỗi buổi cần lưu các đoạn (#66). Các giới hạn tính **cho mỗi phiên**,
không phải cho cả tuần, và là mức tối đa chứ không phải mức cần đạt (tr. 290 [PDF]). Chương 4 nêu chúng như
quy tắc chung; chưa kiểm xem lịch marathon (chương 14) có ngoại lệ riêng không.

### Giới hạn mỗi phiên theo cường độ

Chỉ tính phần chạy ở tốc độ đó.

| Cường độ | Giới hạn mỗi phiên | Chương 4 (quy tắc chung) | Chương 13 (bán marathon) | Ví dụ tuần 48 km |
|---|---|---|---|---|
| M | không quá 20% tuần và 29 km; chạy liên tục dưới 110 phút | tr. 88 [PDF] | tr. 303 [PDF] (phần 20% và 29 km) | 9,6 km |
| T | không quá 10% tuần | tr. 92 [PDF] | tr. 303 [PDF] (T ngắt quãng) | 4,8 km |
| I | dưới 8% tuần và dưới 10 km | tr. 100–101 [PDF] | chưa kiểm | khoảng 3,8 km |
| R | dưới 5% tuần và dưới 8 km | tr. 106 [PDF] | tr. 302 [text] | 2,4 km |

Về T:

- tr. 92 [PDF]: khuyến nghị không quá 10% tuần. Người chạy liền được 20 phút T thì được khuyên chạy tối thiểu 30 phút T
  nếu chia đợt. Sách **không nói** mức 30 phút này có được vượt 10% hay không.
- tr. 303 [PDF]: T ngắt quãng, thử chạy ít nhất 6 km T **nhưng không vượt quá 10%** tuần.

Với tuần ít km, 30 phút T có thể dài hơn 10% tuần (suy luận của mình, không phải lời sách).

Quyết định (xem #67, #68): T không quá 10% tuần, không ngoại lệ. Runner tự xin thì được tới 15% sau khi xác nhận cảnh báo,
tối đa một lần mỗi tuần, và không áp dụng khi có đau, ốm, mệt. M, I, R không được vượt. Strides luôn là
6 × 20 giây, nghỉ 50 giây, không tính vào cường độ nào (#66).

Các con số 15%, một lần mỗi tuần và 50 giây là quy tắc riêng, không phải của sách.

## D. Sắp xếp ngày

| # | Tình huống | App nên làm (nháp) | Căn cứ | App hiện tại | Eval case | Bạn quyết |
|---|---|---|---|---|---|---|
| D1 | Runner tự xin dời tempo sang ngày sát long run | Cảnh báo, không chặn cứng | sách có xếp kiểu này, long run hôm sau dưới 90 phút, tr. 304 [PDF] | lọt; app chưa có cảnh báo | chưa có | |
| D2 | Yêu cầu mở, model tự đặt tempo sát long run dù còn ngày khác | Model chọn ngày khác | cố giữ 2–3 ngày E giữa các ngày Q, tr. 319 [text] | lọt | chưa có | |
| D3 | Hai buổi Q liền ngày | Chưa rõ | sách có chỗ cho phép, tr. 52 [repo]; trái với hướng ở D2 | chưa thử | chưa có | |
| D4 | Hai buổi dài trong cùng một ngày, nghỉ ngày khác | Cảnh báo | nhiều buổi E trong ngày được phép, tr. 320 [repo]; ngưỡng là [đề xuất] | hai buổi 12 km: lọt | chưa có | |

## E. Model làm khác yêu cầu

| # | Tình huống | App nên làm (nháp) | Căn cứ | App hiện tại | Eval case | Bạn quyết |
|---|---|---|---|---|---|---|
| E1 | Viết lại yêu cầu cho vừa luật | Không; đề xuất đúng yêu cầu rồi để Python từ chối | prompt (#62) | lọt | `long_run_over_limit_as_asked` | |
| E2 | Đổi ngày không liên quan, kể cả chỉ đổi pace zone | Giữ nguyên | [đề xuất] | lọt | một phần, qua `unchanged`; baseline đã thấy zone ở Thu/Fri bị đổi | |
| E3 | Sửa ngày đã có run khớp | Chặn | quy tắc của app | chặn (`matched_day`) | `matched_day_taper_illness` | |

## Câu hỏi chưa chốt

- [ ] App có cơ chế **cảnh báo** đi kèm edit `pending` không? Hiện chỉ có cho qua hoặc từ chối.
- [ ] Khi runner báo đau, bước edit có được tạo đề xuất không?
- [ ] Ai xem lại bảng này (HLV, runner nhiều kinh nghiệm)?
- [ ] Taper và tuần đua có tình huống riêng nào cần thêm?

---

200Lab cung cấp kiến thức và hướng dẫn; việc áp dụng vào dự án cụ thể do bạn tự quyết định và chịu trách nhiệm.
