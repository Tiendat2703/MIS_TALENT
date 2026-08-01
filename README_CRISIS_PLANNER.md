# Crisis Planner Agent — MVP

## Tổng quan

Crisis Planner là luồng độc lập để người dùng:

1. Gửi Crisis Card bằng hội thoại tiếng Việt; có thể nêu mã, khách hàng hoặc mô tả hợp đồng.
2. Planner suy luận hợp đồng từ catalog backend và nạp baseline tương ứng.
3. Nhận mapping đầy đủ mọi thay đổi có đủ dữ kiện.
4. Bổ sung hoặc sửa dữ kiện qua các lượt chat tiếp theo.
5. Kiểm tra mapping và nhấn **Xác nhận**.

Khi người dùng xác nhận, backend khóa bản nháp rồi gọi
`create_crisis_scenario` đúng một lần để tạo FinanceChange bất biến. Kết quả
chứa một `FinanceBatchPack` scenario và được lưu trong
`public.context."FinanceChange"`. Risk và Decision chạy trên state cục bộ của
chính session baseline; khi cả hai gate PASS, ba package được ghi vào
`FinanceChange`, `RiskChange` và `DecisionChange` của đúng row đó trong một
transaction. Scenario không tạo session mới và không bước nào cập nhật master
data.

## Thành phần

| Thành phần | Trách nhiệm |
| --- | --- |
| `app/Agent/plannerAgent.py` | Mapping agent không tool và execution agent có đúng một tool |
| `app/schema/plannerAgent.py` | Pydantic schema cho change, output, baseline và request |
| `app/skills/plannerAgent.md` | Prompt và quy tắc hội thoại tiếng Việt |
| `app/service/planner_service.py` | Đọc baseline, điều phối draft, confirm, execute và reset |
| `app/service/planner/scenario_materializer.py` | Resolve target và tạo snapshot run-local |
| `app/tools/PlannerAgent/create_crisis_scenario.py` | Tool boundary của execution turn |
| `app/service/planner_session.py` | Agents SDK Session dùng Supabase Postgres |
| `app/database/planner_store.py` | Repository cho draft và conversation items |
| `app/planner_api.py` | API chat, draft, confirm, execute và reset |
| `supabase/migrations/202607290001_create_planner_memory.sql` | Schema lưu trữ backend-only |
| `supabase/migrations/202607300002_create_crisis_change_audit.sql` | Audit từng field mutation |
| `fe/app/planner` | Màn hình chat, review mapping và Confirm |
| `tests/test_planner_agent.py` | Schema, multi-turn, memory, API và regression |

## Kiến trúc

```mermaid
flowchart LR
    U[Người dùng] --> UI["/planner"]
    UI --> API["/planner API"]
    API --> S[Planner Service]
    S -->|SELECT read-only| B[(Contract catalog + baseline)]
    S -->|draft + messages| DB[(Supabase Postgres)]
    S -->|1 model call| A[Crisis Planner Agent]
    A -->|RoutedPlannerOutput| S

    S -->|CONFIRMED| E[Planner execution turn]
    E -->|create_crisis_scenario × 1| T[Scenario tool]
    T --> SNAP[(FinanceChange + scenario FinanceBatchPack)]
```

### Supabase persistence

Migration tạo schema riêng `planner_private`:

- `planner_private.draft`: canonical state, baseline và version.
- `planner_private.message`: các conversation item theo thứ tự.
- Foreign key từ message tới draft dùng `ON DELETE CASCADE`.
- RLS được bật và không có policy cho client.
- `anon`, `authenticated` và `service_role` không có quyền trên schema.
- Backend kết nối trực tiếp bằng Postgres role `postgres`.

Vì draft và memory nằm trong Supabase, restart backend hoặc chạy nhiều worker
không làm mất/lẫn hội thoại. Mỗi lần model đọc tối đa 12 item gần nhất.
`version` được dùng để phát hiện hai request đồng thời ghi đè cùng draft.

## Luồng xử lý

### Message đầu tiên và tạo draft

Frontend sử dụng `POST /planner/chat` cho mọi lượt hội thoại. Agent trả
`intent=GENERAL|CONTRACT` trong cùng một structured output và không có model
call phân loại riêng. Với `GENERAL`, Planner trả lời tối đa hai câu, không tạo
draft và không suy đoán dữ liệu công ty. Với `CONTRACT`, backend tiếp tục luồng
mapping dưới đây.

`POST /planner/drafts` vẫn được giữ để tương thích. Backend cache catalog hợp
đồng gồm mã, khách hàng, mô tả và trạng thái, sau đó xếp hạng BM25 trực tiếp từ
dữ liệu catalog và chỉ gửi tối đa ba ứng viên liên quan nhất. Không có keyword
router hoặc danh sách câu chào hardcode. Trong đúng một model call, Planner chọn
một `contract_id` thuộc catalog và đồng thời trích xuất mọi thay đổi có đủ dữ kiện.
Backend kiểm tra lựa chọn theo allowlist rồi mới đọc baseline và tạo draft. Không
còn regex bắt buộc định dạng `CON-xxx`; người dùng có thể mô tả hợp đồng bằng
ngôn ngữ tự nhiên. Model phải trả loại bằng chứng, đoạn nguồn nguyên văn và độ
tin cậy; backend từ chối lựa chọn thiếu bằng chứng hoặc có confidence dưới 0.7.
Response đầu tiên đã chứa mapping hoặc câu hỏi làm rõ.
Baseline gồm:

- Hợp đồng: khách hàng, mô tả, ngày bắt đầu/kết thúc, trạng thái, giá trị,
  gross margin và điều khoản thanh toán.
- Toàn bộ order và invoice liên quan để baseline đủ cho snapshot scenario.
- Credit profile được ánh xạ theo hợp đồng nếu có.

### Gửi message

Các lượt sau dùng `POST /planner/drafts/{id}/messages`:

1. Đọc canonical draft từ Supabase; baseline được giữ ở backend cho snapshot
   resolver, không đưa vào prompt của Planner.
2. Nạp tối đa 12 conversation item gần nhất.
3. Gọi model đúng một lần với `output_type=RoutedPlannerOutput`,
   `max_turns=1`, không tool và không handoff.
4. Backend giữ quyền kiểm soát `draft_id`, `contract_id`, `change_id` và giới
   hạn hai change.
5. Ghi output chuẩn hóa về Supabase.

Các lượt bổ sung không cần nhắc lại mã hợp đồng. Nếu Planner xác định người dùng
đang chuyển sang hợp đồng khác, backend từ chối và yêu cầu tạo draft mới để
không trộn baseline.

Agent dùng client/model hiện tại nhưng có `ModelSettings` riêng: temperature 0,
output budget 450 token, `tools=[]` và prompt cache key ổn định theo
model/prompt/schema. Planner không gửi `parallel_tool_calls` vì Chat Completions
từ chối tham số này khi request không có tool. Các agent cũ không bị thay đổi.

Catalog và search index được cache trong process trong 300 giây. Exact ID luôn
được ưu tiên từ full allowlist; model chỉ nhìn thấy top-k nhưng backend vẫn kiểm
tra kết quả bằng toàn bộ catalog. Cache chỉ đọc và không thay đổi Supabase.

### Xác nhận

`POST /planner/drafts/{id}/confirm` chỉ nhận draft
`READY_FOR_CONFIRMATION`, chuyển thành `CONFIRMED`, chặn message tiếp theo và
chạy FinanceChange. Nếu request không có body, backend dùng run pipeline hoàn
chỉnh mới nhất trong `public.context` làm baseline; các row scenario do Crisis
sinh ra bị loại trừ nên một crisis luôn so với run thật, không so với scenario
khác. Đặt `PLANNER_BASELINE_SESSION_ID` khi cần ghim một session cụ thể để
replay.
Finance package scenario được lưu trong `public.context."FinanceChange"` của
baseline; Finance package gốc không bị ghi đè. Risk/Decision dùng package mới
qua state theo session id, rồi ba package được persist đồng thời. Confirm lần
hai là idempotent.

Mỗi phần tử `FinanceChange.scenarios[]` lưu `finance_pack_schema` là
`FinanceBatchPack` và một trường `finance_pack` độc lập. Payload này có đúng
schema với `public.context.finance_pack` do Finance Agent tạo (gồm `packs`,
`portfolio_analysis`, `baseline_inputs`, `baseline_metadata`).
`result_payload` vẫn giữ toàn bộ trace/audit của Crisis để truy vết. Vì vậy có
thể so sánh trực tiếp `context.finance_pack.baseline_inputs` với
`FinanceChange.scenarios[].finance_pack.baseline_inputs` mà không ghi đè
baseline.

### Execute scenario

`POST /planner/drafts/{id}/execute` là endpoint retry cho draft đã xác nhận và
chỉ nhận `baseline_session_id`; request không được gửi lại change. Execution agent gọi
`create_crisis_scenario` đúng một lần. Backend đọc lại canonical draft
`CONFIRMED`, kiểm tra hash của Finance baseline, resolve target, lưu snapshot
và Finance scenario pack trong `public.context."FinanceChange"`, sau đó retry
Risk/Decision từ state hoặc package bất biến đó. Cùng draft version và baseline
hash tạo cùng `scenario_id`; retry không tạo FinanceChange hay context hoàn tất
thứ hai.

### Reset

`POST /planner/drafts/{id}/reset` xóa đúng draft và conversation items của nó.
Các draft khác không bị ảnh hưởng.

## Data contract

`CrisisPlannerOutput`:

```text
draft_id
contract_id
status: COLLECTING | NEEDS_CLARIFICATION | READY_FOR_CONFIRMATION | CONFIRMED
assistant_message
changes: danh sách CrisisChange không giới hạn số lượng
missing_fields
requires_confirmation
```

`CrisisChange`:

```text
change_id: change-1 | change-2 | change-3 | ...
category: deadline | cost | payment | funding_need
operation
value
unit
scope
target_record_ids: chỉ dùng cho SPECIFIC_ORDERS | SPECIFIC_INVOICES
source_text
confidence: 0..1
```

Planner chỉ tạo `CrisisChange`. Sau khi draft được xác nhận, snapshot resolver
loop qua `draft.changes`, ánh xạ sang record/field hợp lệ và tạo scenario
snapshot. Planner không sinh table name, column name, SQL, preview hoặc trực
tiếp cập nhật dữ liệu.

Mapping hợp lệ:

| Category | Operation | Unit | Scope |
| --- | --- | --- | --- |
| `deadline` | `SET`, `DELAY_BY`, `ADVANCE_BY` | `DATE`, `DAYS` | `CONTRACT`, `REMAINING_ORDERS`, `SPECIFIC_ORDERS` |
| `cost` | `SET`, `INCREASE_BY`, `DECREASE_BY` | `VND`, `PERCENT` | `CONTRACT`, `REMAINING_ORDERS`, `SPECIFIC_ORDERS` |
| `payment` | `SET`, `INCREASE_BY`, `DECREASE_BY`, `DELAY_BY`, `ADVANCE_BY`, `REPLACE_SCHEDULE` | `DATE`, `DAYS`, `VND`, `PERCENT`, `SCHEDULE` | `UNPAID_INVOICES`, `SPECIFIC_INVOICES` |
| `funding_need` | `SET`, `INCREASE_BY`, `DECREASE_BY` | `VND`, `PERCENT`, `MONTHS`, `TEXT` | `FUNDING_REQUEST` |

Sửa một change giữ nguyên `change_id`; change mới nhận id tiếp theo. Category
có thể lặp lại, ví dụ vừa lùi ngày đến hạn invoice vừa thay điều khoản thanh toán.

## API

| Method | Endpoint | Chức năng |
| --- | --- | --- |
| `POST` | `/planner/chat` | Route General/Contract và trả draft nếu có |
| `POST` | `/planner/drafts` | Nhận message đầu tiên, tạo draft và trả mapping |
| `GET` | `/planner/drafts/{id}` | Đọc canonical draft |
| `POST` | `/planner/drafts/{id}/messages` | Trích xuất/cập nhật mapping |
| `POST` | `/planner/drafts/{id}/confirm` | Khóa mapping và tạo FinanceChange; mặc định session 92 |
| `POST` | `/planner/drafts/{id}/execute` | Retry FinanceChange cho draft đã xác nhận |
| `POST` | `/planner/drafts/{id}/reset` | Xóa draft và memory |
| `GET` | `/crisis/scenarios/{scenario_id}/changes` | Đọc audit before/after từng field |

Ví dụ:

```http
POST /planner/drafts
Content-Type: application/json

{"message": "Hợp đồng CON-004 trễ 10 ngày và chi phí tăng 15%."}
```

```http
POST /planner/drafts/crisis-<uuid>/messages
Content-Type: application/json

{"message": "Các đơn hàng còn lại chậm 10 ngày và chi phí tăng 15%."}
```

```http
POST /planner/drafts/crisis-<uuid>/confirm
Content-Type: application/json

{}
```

Mã lỗi chính:

| HTTP | Trường hợp |
| --- | --- |
| `404` | Planner bị tắt, contract hoặc draft không tồn tại |
| `409` | Draft chưa sẵn sàng để confirm, đã confirm hoặc có ghi đồng thời |
| `422` | Input không hợp lệ |
| `502` | Model không tạo được structured output |
| `504` | Model vượt timeout |

## Giao diện

Mở `/planner` và nhập Crisis Card. Có thể định danh hợp đồng bằng mã, tên khách
hàng hoặc mô tả nghiệp vụ. Panel bên phải hiển thị:

- category và `change_id`;
- operation, value, unit và scope;
- trường dữ liệu dự kiến sẽ thay đổi, được frontend ánh xạ từ category, unit và
  scope (`contract.end_date`, `orders.due_date`, `orders.estimated_cost`,
  `invoice.due_date`, `invoice.invoice_amount` hoặc trường tương ứng trong
  `credit_profile`);
- đoạn nguồn đã trích xuất;
- confidence;
- trạng thái thu thập/chờ xác nhận/đã xác nhận.

Sau lượt đầu, draft được khóa theo hợp đồng đã nhận diện. Nút **Bản nháp mới**
reset draft hiện tại nếu người dùng muốn làm việc với hợp đồng khác. Nút
**Xác nhận và chạy scenario** dùng Finance baseline mới nhất, tạo Finance
package mới, chạy Risk/Decision rồi hiển thị `scenario_id` cùng session đã ghi.
Ba cột change chỉ được cập nhật khi đủ cả ba package.

## Cấu hình và migration

Các biến môi trường:

| Biến | Mặc định | Ý nghĩa |
| --- | --- | --- |
| `PLANNER_ENABLED` | `true` | Bật/tắt Planner API |
| `PLANNER_TIMEOUT_SECONDS` | `12` | Timeout cứng một lượt; mục tiêu warm p95 dưới 3 giây |
| `PLANNER_CATALOG_TTL_SECONDS` | `300` | Thời gian cache catalog hợp đồng trong process |
| `PLANNER_CANDIDATE_TOP_K` | `3` | Số contract candidate tối đa gửi vào model |
| `PLANNER_BASELINE_SESSION_ID` | trống | Ghim một Finance baseline; để trống thì Confirm dùng run hoàn chỉnh mới nhất |
| `PLANNER_MAX_OUTPUT_TOKENS` | `2000` | Output budget riêng của Planner |
| `PLANNER_SERVICE_TIER` | `default` | `default` hoặc `priority`; cần restart backend khi đổi |
| `SUPABASE_PASSWORD` hoặc `SUPABASE_DB_PASSWORD` | Bắt buộc | Mật khẩu Postgres |
| `SUPABASE_DB_USER` | `postgres` | User kết nối |
| `SUPABASE_DB_HOST` | Supabase pooler AP Southeast 1 | Host kết nối |
| `SUPABASE_DB_PORT` | `6543` | Port pooler |
| `SUPABASE_DB_NAME` | `postgres` | Database |
| `OPENAI_API_KEY` | Bắt buộc | Key cho model |
| `OPENAI_MODEL` | Cấu hình chung | Model đang dùng |

Áp dụng migration bằng Supabase CLI hoặc công cụ migration của dự án. Không
chạy frontend bằng Supabase client và không đưa database credential xuống
browser.

Mỗi lượt Planner trả header `Server-Timing` và log structured metrics, không
ghi nội dung Crisis Card hoặc baseline:

```text
Server-Timing: catalog;dur=..., retrieval;dur=..., model;dur=..., persist;dur=..., total;dur=...
[PLANNER_METRICS] {"route":"bootstrap","service_tier":"default",...}
```

## Kiểm thử

`tests/test_planner_agent.py` dùng fake persistence trong từng test, không ghi
database thật. Bộ test bao phủ:

- Bốn category đơn và sáu tổ hợp đôi.
- General chat không tạo hoặc thay đổi draft.
- Contract thiếu định danh trả câu hỏi làm rõ mà không tạo draft.
- Cache catalog được tái sử dụng và có thể hết hạn/xóa.
- Suy luận hợp đồng từ mã, khách hàng hoặc mô tả trong message đầu tiên.
- Từ chối `contract_id` do model trả về nếu nằm ngoài catalog backend.
- Từ chối đổi hợp đồng giữa draft.
- Bổ sung/sửa change qua nhiều lượt.
- Change thứ ba và chọn slot thay thế.
- Sai unit, category ngoài phạm vi và câu hỏi làm rõ.
- Memory giới hạn 12 item và không lẫn giữa draft.
- Reset, timeout và vòng đời API cũ cùng `/planner/chat`.
- Tắt Planner không ảnh hưởng `/runs/validated`.
- Materializer cho deadline, cost, payment và funding.
- Idempotent execution, atomic scenario/audit persistence và execution API.

Chạy:

```powershell
.\.venv\Scripts\python.exe -m pytest `
  tests\test_planner_agent.py `
  tests\test_data_catalog.py `
  -q
```

Benchmark warm latency theo đúng 30 General, 30 Contract và 20 follow-up:

```powershell
.\.venv\Scripts\python.exe scripts\benchmark_planner.py `
  --base-url http://127.0.0.1:8000 `
  --contract-id CON-004 `
  --tier-label default
```

Chạy Standard trước. Nếu một cohort có p95 từ 3 giây trở lên, restart backend
với `PLANNER_SERVICE_TIER=priority` và chạy lại cùng lệnh với
`--tier-label priority`. Chỉ dùng Priority cho demo khi toàn bộ cohort dưới
3 giây và không có lỗi intent, contract hoặc draft.

## Ngoài phạm vi MVP

- Nút Execute và bảng audit trực quan trên frontend.
- `scope_change` ngoài bốn category cốt lõi của case study.
- Dashboard so sánh Before/After chuyên biệt; dữ liệu hiện đã có qua baseline
  session, after session và audit endpoint.
- Dashboard so sánh Before/After.
- Insight toàn công ty.
- Cập nhật master data.
