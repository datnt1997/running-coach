# Học eval qua dự án: bảng theo dõi

Đánh dấu `[x]` khi xong. Mỗi buổi một bài, khoảng 1 giờ: đọc bài, rồi mở code đối chiếu.
Bấm hoàn thành bài trên trang bài học của 200Lab (file này không ghi tiến độ vào 200Lab).

## Tiến độ

| Xong | Mã | Bài (200Lab) | Phút | Ngày học |
|---|---|---|---|---|
| [ ] | B1 | [Nhìn ổn rồi, nhưng ổn cho việc gì?](https://learn.200lab.io/courses/do-chat-luong-model-va-ung-dung-ai/lessons/mo-dau-khoa-ai-evaluation-demo-task-evidence-va-quyet-dinh?utm_source=mcp&utm_medium=claude-code&utm_campaign=get) | 15 | |
| [ ] | B2 | [Viết eval case sao cho phép chấm không tự đánh lừa mình](https://learn.200lab.io/courses/do-chat-luong-model-va-ung-dung-ai/lessons/eval-case-rubric-chon-grader-va-data-leakage-trong-phep-cham?utm_source=mcp&utm_medium=claude-code&utm_campaign=get) | 22 | |
| [ ] | B3 | [Một nghìn dòng test có nói được chuyện ngoài đời không?](https://learn.200lab.io/courses/do-chat-luong-model-va-ung-dung-ai/lessons/evaluation-dataset-holdout-split-contamination-sampling-va-uncertainty?utm_source=mcp&utm_medium=claude-code&utm_campaign=get) | 21 | |
| [ ] | B4 | [Điểm tổng tăng rồi, đã đủ để nhận thay đổi chưa?](https://learn.200lab.io/courses/do-chat-luong-model-va-ung-dung-ai/lessons/paired-evaluation-regression-analysis-va-evidence-based-decision-note?utm_source=mcp&utm_medium=claude-code&utm_campaign=get) | 20 | |
| [ ] | B5 | [CI đã xanh dù phần agent vừa sửa vẫn chạy sai](https://learn.200lab.io/courses/hanh-trang-cho-vibe-coder-git-frontend-backend-secret-cach-to-chuc-du-lieu-test-va-ci/lessons/ht-15?utm_source=mcp&utm_medium=claude-code&utm_campaign=get) | 15 | |

## B1 · Nhìn ổn rồi, nhưng ổn cho việc gì?

| Hiểu | # | Khái niệm | Nguồn | Nghĩa ngắn | Trong code |
|---|---|---|---|---|---|
| [ ] | 1 | Eval phục vụ một quyết định | 200Lab | Đo để trả lời "có đổi model không" | `evals/plan_edit/CONTRACT.md`, mục Decision |

- [ ] **Checkpoint** (own): Nói trong một câu: eval này giúp bạn quyết định gì?

Ghi chú của tôi:


## B2 · Viết eval case sao cho phép chấm không tự đánh lừa mình

| Hiểu | # | Khái niệm | Nguồn | Nghĩa ngắn | Trong code |
|---|---|---|---|---|---|
| [ ] | 2 | Case contract | 200Lab | Input, context, hành vi mong đợi, lỗi không chấp nhận, cách chấm | `evals/plan_edit/cases/*.json` |
| [ ] | 3 | Deterministic grader | 200Lab | Chấm bằng code theo quy tắc cố định | `evals/plan_edit/grade.py` |
| [ ] | 4 | Đúng schema chưa chắc đúng quyết định | 200Lab | Parse được vẫn có thể sai | `changed_days` bên cạnh `reasons` |
| [ ] | 5 | Chấm theo hành vi khi nhiều đáp án đúng | 200Lab | Nêu điều phải đúng, không so nguyên văn | `required`, `unchanged`, `may_change` |
| [ ] | 6 | Data leakage | 200Lab | Đáp án lọt vào prompt | Prompt trong `app/agent/plan_edits.py` |
| [ ] | 7 | Case unresolved | 200Lab | Chưa chốt tiêu chuẩn thì báo riêng | Chưa có case loại này |

- [ ] **Checkpoint** (own): Chỉ ra năm phần case contract trong `missed_easy_open_request`; ghi lại phần nào thiếu.

Ghi chú của tôi:


## B3 · Một nghìn dòng test có nói được chuyện ngoài đời không?

| Hiểu | # | Khái niệm | Nguồn | Nghĩa ngắn | Trong code |
|---|---|---|---|---|---|
| [ ] | 8 | Dev set và holdout | 200Lab | Tập đã dùng để chỉnh không còn đo độc lập | 5 case hiện tại là dev set |
| [ ] | 9 | Challenge set | 200Lab | Tập case khó, không đại diện traffic thật | 5 case hiện tại |
| [ ] | 10 | Uncertainty, khoảng Wilson | 200Lab | Mẫu nhỏ thì kết luận yếu | Cách đọc "15/15" |
| [ ] | 11 | Dao động giữa các lần chạy | 200Lab | Cùng case, output có thể khác | `--repeats 3` |

- [ ] **Checkpoint** (own): Viết lại câu "15/15" kèm giới hạn của kết luận.

Ghi chú của tôi:


## B4 · Điểm tổng tăng rồi, đã đủ để nhận thay đổi chưa?

| Hiểu | # | Khái niệm | Nguồn | Nghĩa ngắn | Trong code |
|---|---|---|---|---|---|
| [ ] | 12 | Paired evaluation | 200Lab | So hai bản trên từng case | `evals/compare.py` |
| [ ] | 13 | Regression, regression set | 200Lab | Case trước đúng, nay sai | Verdict `regressed` |
| [ ] | 14 | Acceptance rule viết trước | 200Lab | Chốt tiêu chí khi chưa biết kết quả | `CONTRACT.md`, Acceptance rule |
| [ ] | 15 | Decision note | 200Lab | Đề xuất, bằng chứng, điều chưa biết, người quyết định | Chưa có |

- [ ] **Checkpoint** (own): Viết decision note cho việc giữ `gemini-4-hydrogen`.

Ghi chú của tôi:


## B5 · CI đã xanh dù phần agent vừa sửa vẫn chạy sai

| Hiểu | # | Khái niệm | Nguồn | Nghĩa ngắn | Trong code |
|---|---|---|---|---|---|
| [ ] | 16 | Lách test | 200Lab | Sửa test, code riêng cho test, dừng sớm | Rủi ro sửa `expect` trong case |

- [ ] **Checkpoint** (own): Bật rule cấm agent sửa `tests/**` và `evals/plan_edit/cases/**`, thử và thấy bị từ chối.

Ghi chú của tôi:

## Ngoài các bài trên

| Hiểu | # | Khái niệm | Nguồn | Nghĩa ngắn | Trong code |
|---|---|---|---|---|---|
| [ ] | 17 | Gate | own (skill `llm-eval-design`) | Lệnh thoát khác 0 khi vi phạm quy tắc | `evals/compare.py` |

Để sau: các bài về trace, repeatable evaluation và AI judge trong khóa "Đo chất lượng model và ứng dụng AI" (eval này chưa dùng judge).

---

200Lab cung cấp kiến thức và hướng dẫn; việc áp dụng vào dự án cụ thể do bạn tự quyết định và chịu trách nhiệm.
