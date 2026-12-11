# Báo cáo Day 25: SRE cho dịch vụ LLM

Họ tên: Phan Trung Hiếu · MSSV: 2A202603763 · Máy đo (CPU, số lõi, OS, Python): AMD64 (AuthenticAMD), 12 luồng, Windows 11 (Windows-11-10.0.26300-SP0), Python 3.14.3

Mọi số liệu dẫn kèm đường dẫn tệp trong `results/`.

## Phần A: SLI, SLO và baseline

**A1.** SLI đã chọn và lý do tách TTFT/TPOT:
* **Các SLI và mục tiêu SLO (30 ngày):**
  * **Availability / Success rate:** Tỷ lệ request hoàn tất hợp lệ (HTTP 200, không lỗi 5xx/timeout) $\ge 99.0\%$.
  * **Latency SLI (tách đôi cho streaming):**
    * **TTFT (Time To First Token):** Thời gian từ lúc gateway nhận request đến khi trả về token đầu tiên, mục tiêu $p95 \le 800\text{ ms}$.
    * **TPOT (Time Per Output Token):** Thời gian trung bình sinh mỗi token tiếp theo sau token đầu tiên, giữ ổn định nhanh hơn tốc độ đọc của người dùng (~$9\text{–}15\text{ ms/token}$).
  * **Goodput / Quality SLI:** Tỷ lệ request vừa thành công vừa thỏa mãn ngưỡng độ trễ SLO $\ge 99.0\%$ (`meets_slo = true` ở `results/baseline.json`).
* **Lý do tách TTFT và TPOT thay vì gộp `total_ms`:**
  * Tổng thời gian hoàn thành (`total_ms`) phụ thuộc tuyến tính vào độ dài câu trả lời (số token sinh ra) nên không phản ánh đúng trải nghiệm trên giao diện streaming.
  * **TTFT** quyết định cảm nhận phản hồi tức thì của người dùng (giảm tỷ lệ bỏ cuộc khi chờ), còn **TPOT** quyết định độ mượt khi chữ hiển thị liên tục.
  * Về mặt hạ tầng, TTFT bị chi phối bởi giai đoạn *prefill* (nặng tính toán compute) và hàng đợi vào slot, trong khi TPOT bị chi phối bởi giai đoạn *decode* (nặng băng thông bộ nhớ KV-cache). Tách hai chỉ số giúp khoanh vùng đúng nút thắt cổ chai.

**A2.** p95 TTFT tự tính và so với `results/baseline.json`:
* Tự tính phân vị thứ 95 trên trường `ttft_ms` của toàn bộ `137` bản ghi trong `results/baseline.requests.jsonl` cho kết quả **206.4 ms**, khớp chính xác với giá trị `ttft_ms.p95 = 206.4` trong `results/baseline.json`.
* Các chỉ số baseline đầy đủ trong `results/baseline.json` (`requests = 137`, `success_rate = 1.0`, `good_rate = 1.0`, `meets_slo = true`):
  * **TTFT:** `p50 = 134.9 ms`, `p95 = 206.4 ms`, `p99 = 288.1 ms` (thấp hơn nhiều so với ngưỡng SLO $800\text{ ms}$).
  * **TPOT:** `p50 = 8.89 ms`, `p95 = 9.45 ms`.

**A3.** Error budget 30 ngày (phút, số request lỗi ở 300 req/phút):
* Với SLO $99.0\%$ trong cửa sổ 30 ngày, ngân sách lỗi (error budget) cho phép là $1\% = 0.01$:
  * **Tính theo phút:**
    $$30 \times 24 \times 60 \times 0.01 = 432\text{ phút (tương đương 7 giờ 12 phút)}$$
  * **Tính theo số request lỗi ở lưu lượng $300\text{ req/phút}$:**
    $$432\text{ phút} \times 300\text{ req/phút} = 129\,600\text{ request lỗi}$$
    *(trên tổng số $43\,200 \times 300 = 12\,960\,000\text{ request}$ trong 30 ngày).*

## Phần B: Resilience dưới chaos

**B1.** Bảng trước/sau theo từng hook:

| Thay đổi | errors: success / p95 / amp | outage: success / p95 / amp | ratelimit: success / p95 / amp |
|---|---|---|---|
| starter (`results/before/chaos.json`) | 0.7681 / 164.6 ms / 1.0 | 0.0 / null / 1.0 | 0.8519 / 194.6 ms / 1.0 |
| Policy cuối: Retry + Backoff/Jitter + CircuitBreaker + Fallback (`results/chaos.json`) | 1.0 / 225.6 ms / 1.29 | 1.0 / 192.6 ms / 1.261 (`fallback_share = 1.0`) | 0.8642 / 913.2 ms / 1.358 (`good_rate = 0.8025`) |

* **Tác động theo từng hook (`results/before/chaos.json` $\rightarrow$ `results/chaos.json`):**
  * **`errors`:** Retry tối đa 3 lần (`max_attempts = 3`) kèm exponential backoff + full jitter (`base = 0.05s`, `cap = 0.4s`) nâng `success_rate` từ `0.7681` lên `1.0`, `ttft_p95` chỉ tăng nhẹ lên `225.6 ms` (vẫn đạt SLO $\le 800\text{ ms}$) với mức khuếch đại tải `amp = 1.29`.
  * **`outage`:** `CircuitBreaker` (`breaker_failure_threshold = 3`, `breaker_reset_s = 2.0`) ngắt mạch `main-large` sau 3 lỗi liên tiếp và định tuyến toàn bộ sang `fallback-small` (`fallback_share = 1.0`), cứu `success_rate` từ `0.0` lên `1.0` với `ttft_p95 = 192.6 ms`.
  * **`ratelimit`:** Tôn trọng `retry-after` giúp nhích `success_rate` từ `0.8519` lên `0.8642` (`amp = 1.358`), nhưng đẩy `ttft_p95` lên `913.2 ms`.

**B2.** Status được retry và lý do:
* **Các mã được retry (`is_retryable` trong `submission/policy.py`):** `{429, 500, 502, 503, 504}`.
* **Lý do:** Đây là nhóm lỗi tạm thời (transient errors) ở phía provider hoặc tầng cổng trung gian (`429 Too Many Requests` do giới hạn tốc độ tạm thời; `500/502/503/504` do quá tải hoặc gián đoạn kết nối nhất thời), việc chờ ngắn và thử lại có khả năng thành công cao. Các mã lỗi `4xx` cố định của client (`400`, `401`, `403`, `404`) không được retry vì request sai cú pháp, thiếu quyền hoặc sai đường dẫn — thử lại không thể thành công mà chỉ làm tăng `amp` và chiếm dụng slot xử lý.

**B3.** Đánh đổi `retry-after` với TTFT ở `ratelimit`:
* Trong `results/before/chaos.json`, khi không retry, hook `ratelimit` đạt `success_rate = 0.8519` và `ttft_p95 = 194.6 ms`. Khi bật retry tôn trọng header `retry-after` (dù đã chặn trần `cap = 0.4s`, `max_attempts = 3`) ở `results/chaos.json`, `success_rate` tăng nhẹ lên `0.8642` nhưng `ttft_p95` tăng vọt từ `194.6 ms` lên `913.2 ms` — vượt ngưỡng SLO $800\text{ ms}$, kéo `good_rate` xuống còn `0.8025`.
* **Kết luận đánh đổi:** Với hệ thống streaming đặt SLO chặt trên TTFT, việc ngủ chờ `retry-after` qua nhiều vòng retry có thể biến một request thành công về mặt HTTP (200) thành một request vi phạm SLO độ trễ. Để tối ưu `good_rate`, khi gặp `429` có `retry-after` lớn hơn ngân sách thời gian còn lại, nên giảm `cap` xuống thấp hơn (`~0.15–0.2s`) hoặc chuyển thẳng sang `fallback-small` thay vì chờ đợi.

## Phần C: Công bằng giữa tenant và load shedding

**C1.** Cách chọn `tenant_rate_per_s`, `tenant_burst`:
* Cấu hình trong `submission/policy.py`: `tenant_rate_per_s = 10.0`, `tenant_burst = 15` (cùng `max_inflight = 10`).
* **Cơ sở lựa chọn:**
  * Mức `10.0 req/s` và `burst = 15` đủ cao để tenant bình thường (`shop`) có lưu lượng vừa phải và các nhịp tăng tự nhiên không bao giờ bị giới hạn oan.
  * Đồng thời, ngưỡng này thấp hơn rõ rệt mức spam `30 req/s` của `noisy`: `noisy` tiêu thụ hết 15 token dự trữ trong chưa đầy 1 giây đầu tiên, sau đó bị từ chối ngay tại biên bằng mã `429` (~2/3 lưu lượng dư thừa) trước khi kịp chiếm slot của model.

**C2.** 503 sớm so với xếp hàng, số `shop`/`noisy` trước và sau:
* **Cơ chế:** Khi không giới hạn hàng đợi (`results/before/fairness.json`), lưu lượng ồ ạt từ `noisy` làm tắc nghẽn phía trước 6 slot decode của `main-large`. Các request của `shop` bị xếp hàng chờ phía sau nên dù vẫn nhận HTTP 200 thì `ttft_p95` đã vọt lên gần 10 giây, phá hỏng `good_rate`. Khi kết hợp `TokenBucket` và `should_shed` (trả `503` sớm khi `inflight >= 10` hoặc khi `recent_p95_ttft_ms >= 700 ms` và `inflight >= 5`, luôn chừa tối thiểu 3 slot để cập nhật số đo tránh deadlock), hệ thống từ chối sớm tải dư thừa để giữ độ trễ thấp cho các request được nhận.
* **Số liệu đối chiếu (`results/before/fairness.json` $\rightarrow$ `results/fairness.json`):**
  * **`shop` (tenant bình thường):**
    * *Trước (`results/before/fairness.json`):* `success_rate = 0.9444` (34 HTTP 200, 2 HTTP 504), `ttft_p95 = 9954.3 ms`, `good_rate = 0.1111`.
    * *Sau (`results/fairness.json`):* `success_rate = 0.9444` (34 HTTP 200, 2 HTTP 503), `ttft_p95 = 246.0 ms`, `good_rate = 0.9444` (cải thiện gấp 8.5 lần, bảo toàn trọn vẹn 34 request thành công).
  * **`noisy` (tenant spam 30 req/s):**
    * *Trước (`results/before/fairness.json`):* `success_rate = 0.8885` (271 HTTP 200, 28 HTTP 429, 6 HTTP 504), `ttft_p95 = 9893.5 ms`, `good_rate = 0.0557`.
    * *Sau (`results/fairness.json`):* `success_rate = 0.341` (104 HTTP 200, 191 HTTP 429, 10 HTTP 503), `ttft_p95 = 328.2 ms`, `good_rate = 0.341`.

**C3.** Token bucket khi có nhiều replica và bản production:
* Nếu chạy $N$ replica gateway ở môi trường production mà lưu `TokenBucket` trong RAM riêng của từng process, hạn mức thực tế của một tenant sẽ bị nhân lên $N$ lần ($N \times \text{rate\_per\_s}$ và $N \times \text{burst}$), làm mất tác dụng chống spam khi có nhiều replica.
* **Giải pháp cho production:**
  1. **Kho trạng thái tập trung (Redis):** Lưu số token và mốc thời gian nạp cuối theo khóa `tenant_id` trong Redis, dùng **Lua script** để tính nạp token và trừ 1 token trong một thao tác nguyên tử (atomic), đảm bảo nhất quán trên mọi replica.
  2. **Chia nhỏ hạn mức cục bộ + Fail-open:** Với hệ thống lưu lượng rất cao muốn giảm độ trễ gọi Redis ở mỗi request, có thể chia quota theo số replica hiện hoạt (`rate_per_s / N`, `burst / N`) hoặc đồng bộ bất đồng bộ theo lô nhỏ, kèm cơ chế fail-open nếu Redis tạm mất kết nối để không làm gián đoạn dịch vụ.

## Phần D: Capacity, đầu gối, Little's law

**D1.** Đầu gối trước và sau, goodput theo offered:

| `offered_rps` | Trước (`results/before/ramp.csv`): `goodput_rps` (`ttft_p95_ms`) | Sau (`results/ramp.csv`): `goodput_rps` (`ttft_p95_ms`) |
|---|---|---|
| 4 | 3.50 (153.5 ms) | 3.50 (152.9 ms) |
| 8 | 6.33 (192.8 ms) | 6.33 (183.1 ms) |
| 12 | 11.83 (409.4 ms) | 11.50 (339.5 ms) |
| 16 | 14.50 (924.5 ms) $\leftarrow$ vỡ SLO | 15.83 (380.0 ms) |
| 20 | 7.17 (1573.6 ms) $\leftarrow$ sụp | 15.17 (395.9 ms) |
| 24 | 7.17 (3175.5 ms) | 16.00 (444.0 ms) |
| 28 | 3.00 (5182.6 ms) | 16.17 (461.9 ms) = 100% `max_goodput_rps` |

* **Phân tích điểm đầu gối (knee):**
  * **Trước (`results/before/ramp.csv`, `results/before/ramp_meta.json`):** Điểm đầu gối nằm quanh `12–16 req/s`. Tại `offered_rps = 16`, goodput đạt đỉnh `max_goodput_rps = 14.5 req/s` nhưng `ttft_p95` đã vọt lên `924.5 ms` (`first_step_below_slo_rps = 16`). Khi tải tăng tiếp lên `20–28 req/s`, hàng đợi phình to gây sụp đổ tắc nghẽn: `ttft_p95` leo lên `5182.6 ms` và goodput lao dốc xuống còn `3.00 req/s`.
  * **Sau (`results/ramp.csv`, `results/ramp_meta.json`):** Cơ chế load shedding chặn bớt request dư thừa tại cổng vào nên hệ thống không còn hiện tượng sụp goodput sau điểm đầu gối. Goodput tăng lên `max_goodput_rps = 16.17 req/s` và giữ phẳng ở mức `15.17–16.17 req/s` suốt dải quá tải `16–28 req/s`, trong khi `ttft_p95` luôn duy trì trong khoảng `380.0–461.9 ms` (thấp hơn nhiều so với ngưỡng SLO $800\text{ ms}$). *(Ghi chú: `first_step_below_slo_rps = 12` trong `results/ramp_meta.json` xuất phát từ việc hệ thống bắt đầu xả tải sớm nhẹ ở mốc điều tiết để giữ p95 ổn định).*

**D2.** Kiểm Little's law:
* Định luật Little phát biểu: $L = \lambda \times W$, với $L$ là số request đang xử lý đồng thời trong hệ thống, $\lambda$ là thông lượng (req/s), và $W$ là thời gian lưu trú trung bình của một request (giây).
* Ở model chính `main-large`, số slot decode tối đa là $L = 6$. Từ số đo ở `results/baseline.json` (`ttft_p50 = 134.9 ms`, `tpot_p50 = 8.89 ms/token`), với độ dài đầu ra trung bình khoảng 30–32 token, thời gian xử lý một request là:
  $$W \approx 0.135\text{ s} + 31 \times 0.0089\text{ s} \approx 0.41\text{ s}\quad (\text{khoảng } 0.40\text{–}0.42\text{ s})$$
* Thông lượng bão hòa lý thuyết của một replica là:
  $$\lambda = \frac{L}{W} \approx \frac{6}{0.40\text{–}0.42} \approx 14.3\text{–}15.0\text{ req/s}$$
* Con số lý thuyết này khớp sát với thực nghiệm `max_goodput_rps = 14.5 req/s` ở `results/before/ramp_meta.json` và `16.17 req/s` ở `results/ramp_meta.json`.

**D3.** Số replica cho 60 req/s và giả định:
* **Tính toán số replica:**
  * Mỗi replica đạt công suất đỉnh khoảng `15–16 req/s` (`results/ramp_meta.json`). Để vận hành ổn định dưới điểm đầu gối (giữ tải mục tiêu ở mức ~75–80% công suất, tức **12 req/s mỗi replica** để `ttft_p95` duy trì quanh `340–380 ms` như mốc `offered_rps = 12–16` ở `results/ramp.csv`), số replica tối thiểu là:
    $$\lceil 60 / 12 \rceil = 5\text{ replica}$$
  * Bổ sung dự phòng **N+1** (đảm bảo không vỡ SLO khi 1 replica gặp sự cố hoặc đang cập nhật rolling update), cấu hình khuyến nghị là **6 replica** (tương đương 10 req/s mỗi replica ở tải danh định 60 req/s).
* **Các giả định:**
  1. Tài nguyên GPU/model backend nhân bản tuyến tính theo số replica, không có điểm nghẽn chung ở kho trọng số, mạng nội bộ hay bộ lập lịch.
  2. Hạn mức gọi API/GPU (RPM và ITPM/OTPM) của hệ thống đủ lớn để gánh tổng tải $60\text{ req/s}$ ($3\,600\text{ req/phút}$) mà không bị rate limit từ thượng nguồn.
  3. Load balancer chia tải đồng đều giữa các replica (theo số request đang chạy ít nhất — least-inflight) và phân phối độ dài prompt/output giữ nguyên như ở `results/baseline.json` ($W \approx 0.41\text{ s}$).

## Phần E: Cảnh báo, runbook, postmortem

**E1.** Ngưỡng và % budget mỗi rule:
* Cấu hình 3 luật multi-window, multi-burn-rate trong `submission/alerts.json` (tính theo công thức $\text{\% Budget} = \text{burn\_rate} \times \frac{\text{long\_window\_hours}}{720} \times 100\%$):

| Tên luật (`submission/alerts.json`) | `severity` | `long_window_min` / `short_window_min` | Ngưỡng `burn_rate` | % Error budget 30 ngày đốt trong 1 cửa sổ dài | Thời gian phát hiện thực tế (`results/alerts.json`) |
|---|---|---|---|---|---|
| `fast-burn` | `page` | 60 phút / 5 phút | `14.4` | $14.4 \times \frac{1}{720} = \mathbf{2.0\%}$ | 34 phút |
| `slow-burn` | `page` | 360 phút / 30 phút | `6.0` | $6.0 \times \frac{6}{720} = \mathbf{5.0\%}$ | 273 phút |
| `chronic-burn` | `ticket` | 4320 phút (3 ngày) / 360 phút | `1.5` | $1.5 \times \frac{72}{720} = \mathbf{15.0\%}$ | 3422 phút |

* **Kết quả kiểm thử trong `results/alerts.json`:** `fast_burn_paged = true`, `slow_burn_paged = true`, `chronic_ticketed = true`, `chronic_paged = false`, `blip_paged = false`, `noise_pages = 0` (bắt đúng cả 3 kịch bản sự cố theo đúng mức độ nghiêm trọng và không báo động giả với nhiễu ngắn hạn).

**E2.** Runbook cảnh báo page nhanh:
* **Điều kiện kích hoạt:** Cảnh báo `fast-burn` (`severity: page`) bắn khi burn rate vượt `14.4` trên cả cửa sổ 60 phút và 5 phút (tương đương tỷ lệ lỗi $\ge 14.4\%$, đốt $\ge 2\%$ budget mỗi giờ).
* **Bước 1 — Chẩn đoán nhanh trong 3 phút đầu:**
  1. Kiểm tra phân bố mã lỗi (`429`, `500/502/503/504`) và chỉ số `ttft_p95` trên dashboard gateway.
  2. Kiểm tra trạng thái `CircuitBreaker` và tỷ lệ `fallback_share`: xác định lỗi nằm ở model chính `main-large` hay cả `fallback-small`.
  3. Kiểm tra lưu lượng theo từng `tenant_id` để loại trừ khả năng có tenant đột biến lưu lượng gây nghẽn hoặc kích hoạt rate limit thượng nguồn.
* **Bước 2 — Giảm thiểu tức thời (3–10 phút):**
  * **Nếu `main-large` lỗi/timeout diện rộng:** Hạ `breaker_failure_threshold` hoặc ép chuyển tỷ trọng định tuyến sang `fallback-small` để khôi phục ngay tỷ lệ thành công và giữ `ttft_p95 <= 800 ms`.
  * **Nếu lỗi `429` tăng cao kèm `amp` lớn:** Giảm `max_attempts` xuống `1–2` và hạ `cap` của `backoff_delay` xuống `0.15–0.2s` để tránh vòng lặp retry làm tăng độ trễ đuôi.
  * **Nếu nghẽn cục bộ do một tenant hoặc quá tải hàng đợi:** Siết tạm `tenant_rate_per_s` / `tenant_burst` cho tenant gây nhiễu hoặc hạ `max_inflight` để xả tải sớm (`503`) bảo vệ lưu lượng hợp lệ.
* **Bước 3 — Xác nhận phục hồi và đóng sự cố:**
  * Theo dõi tỷ lệ lỗi trên cửa sổ ngắn 5 phút giảm về dưới `1%` và `ttft_p95 <= 800 ms` duy trì ổn định tối thiểu 15 phút trước khi xác nhận đóng page và lên lịch viết postmortem.

**E3.** Postmortem sự cố `fast_burn` (≤ 1 trang):

### Postmortem: Sự cố suy giảm tỷ lệ thành công `fast_burn`
* **Ngày xảy ra:** Phút `7800` đến phút `7860` (từ dữ liệu mô phỏng trong `results/alerts.json`) · **Mức độ:** SEV-2 (Page) · **Tác giả:** On-call SRE
* **Tóm tắt tác động:** Trong 60 phút (từ phút `7800` đến `7860`), dịch vụ LLM gặp tỷ lệ lỗi trung bình **25%** (`error_ratio = 0.25`, tương đương `burn_rate = 25`), làm tiêu hao **4.66%** (`0.0466`) toàn bộ error budget 30 ngày. Hệ thống cảnh báo `fast-burn` phát tín hiệu `page` tự động sau **34 phút** kể từ khi sự cố bắt đầu.
* **Dòng thời gian (Timeline):**
  * **Phút 7800 (`T+0m`):** Tỷ lệ lỗi từ upstream model chính tăng đột ngột từ mức nền lên `25%`.
  * **Phút 7805 (`T+5m`):** Cửa sổ ngắn 5 phút vượt ngưỡng `burn_rate = 14.4`; hệ thống tiếp tục theo dõi điều kiện đồng thời trên cửa sổ dài 60 phút.
  * **Phút 7834 (`T+34m`):** Burn rate trên cả hai cửa sổ 60 phút và 5 phút cùng vượt `14.4` $\rightarrow$ luật `fast-burn` kích hoạt `page` (`fast_burn_paged = true` trong `results/alerts.json`).
  * **Phút 7835–7855 (`T+35m` đến `T+55m`):** Kỹ sư trực xác nhận lỗi tập trung ở model chính, điều chỉnh định tuyến ưu tiên sang `fallback-small` và kiểm soát mức retry để giữ `ttft_p95` trong ngưỡng SLO.
  * **Phút 7860 (`T+60m`):** Upstream ổn định trở lại, tỷ lệ lỗi giảm về dưới `1%`; cảnh báo tự động giải tỏa sau khi cửa sổ ngắn hạ nhiệt.
* **Nguyên nhân gốc rễ (Blameless Root Cause):** Model chính ở hạ tầng upstream gặp sự cố suy giảm chất lượng kéo dài 60 phút với xác suất lỗi 25%. Các lỗi này xuất hiện đan xen với request thành công nên chưa kích hoạt ngắt mạch hoàn toàn ngay lập tức, khiến nhiều request phải thực hiện retry trước khi chuyển sang model dự phòng và làm tiêu hao 4.66% error budget.
* **Điểm làm tốt & Điểm cần cải thiện:**
  * *Điểm làm tốt:* Cấu hình cảnh báo multi-window (`60m / 5m`, ngưỡng `14.4`) phát hiện chính xác sự cố thực tại phút 34, đồng thời loại bỏ hoàn toàn báo động giả từ các nhiễu ngắn hạn (`blip_paged = false`, `noise_pages = 0` trong `results/alerts.json`).
  * *Điểm cần cải thiện:* Cần giảm độ trễ chuyển hướng sang `fallback-small` khi tỷ lệ lỗi của `main-large` duy trì ở mức cao nhưng không hoàn toàn chết hẳn (`partial outage`).
* **Hành động khắc phục (Action Items):**
  1. Giữ ngưỡng ngắt mạch nhạy (`breaker_failure_threshold = 3`) kết hợp `fallback-small` trong `submission/policy.py` để chuyển tải dự phòng sớm hơn.
  2. Bổ sung chỉ số theo dõi trực tiếp `fallback_share` và tỷ lệ lỗi riêng từng model trên dashboard trực chiến để rút ngắn thời gian khoanh vùng xuống dưới 2 phút.
  3. Đưa kịch bản kiểm thử lỗi từng phần 25% kéo dài 60 phút vào bộ kiểm thử hồi quy định kỳ.

## Ghi chú dùng AI

* **Công cụ sử dụng:** Trợ lý AI (Gemini).
* **Mục đích sử dụng:** Giải thích chi tiết cơ chế các kỹ thuật SRE cho dịch vụ LLM (exponential backoff với full jitter, circuit breaker 3 trạng thái, token bucket, load shedding, định luật Little và cảnh báo multi-window multi-burn-rate theo chuẩn Google SRE Workbook); hỗ trợ hoàn thiện mã nguồn trong `submission/policy.py`, cấu hình `submission/alerts.json`, và rà soát công thức tính toán cũng như bố cục báo cáo.
* **Kiểm chứng:** Toàn bộ mã nguồn được chạy thực nghiệm trực tiếp qua `lab.py` trên máy đo cục bộ; mọi số liệu, bảng biểu và kết luận trong báo cáo đều được trích xuất và đối chiếu trực tiếp từ các tệp đầu ra trong thư mục `results/`.