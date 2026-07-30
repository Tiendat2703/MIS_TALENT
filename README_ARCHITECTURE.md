# MIS Talent — Kiến trúc hệ thống đánh giá hợp đồng bằng AI Agent

> Tài liệu thuyết trình kiến trúc **as-built** — cập nhật theo code ngày 22/07/2026.
>
> Thông điệp ngắn: hệ thống không để LLM tự tính hoặc tự phê duyệt. Agent điều phối công việc, các tool tất định đọc dữ liệu có thẩm quyền, tính toán và kiểm tra rule; con người giữ quyền cho mọi hành động nhạy cảm.

## 1. Bài toán hệ thống giải quyết

Hệ thống giúp người quản lý chọn một hợp đồng và nhận được ba lớp phân tích:

1. **Finance** — hợp đồng có hiệu quả tài chính không, dòng tiền và nhu cầu vốn ra sao.
2. **Risk** — rule nào liên quan đến chính hợp đồng, rule nào chỉ phản ánh sức khỏe chung của doanh nghiệp.
3. **Decision** — nên tiếp tục, tiếp tục có điều kiện, thương lượng lại, tạm giữ hay cần bổ sung dữ liệu; nếu phù hợp thì đề xuất sản phẩm ngân hàng.

Kết quả luôn là **khuyến nghị sơ bộ có thể truy vết**, không phải quyết định cuối cùng tự động. Việc gọi precheck ngân hàng chỉ được thực hiện sau khi người có thẩm quyền duyệt đúng tool và đúng bộ tham số.

## 2. Kiến trúc tổng thể

```mermaid
flowchart LR
    U[Người dùng] --> FE[Next.js Web App]
    FE -->|REST + SSE| API[FastAPI]
    API --> ORCH[Validated Pipeline]

    ORCH --> F[Finance Agent]
    F --> VF[Validator: Finance gate]
    VF -->|PASS| R[Risk Agent]
    R --> VR[Validator: Risk gate]
    VR -->|PASS| D[Decision Agent]
    D --> VD[Validator: Decision gate]

    F <--> DB[(Supabase PostgreSQL)]
    R <--> DB
    D <--> DB
    ORCH <--> CTX[(public.context)]

    D --> HITL[Human approval StateStore]
    HITL -->|Approved exact invocation| BANK[Bank precheck adapter]

    ORCH --> LOG[Realtime Event Bus + JSON logs]
    LOG -->|SSE| FE
    VD -->|PASS| DASH[Decision Dashboard]
    DASH --> FE
```

### Nguyên tắc thiết kế

- **LLM suy luận, tool tính toán:** số liệu tài chính và rule result được tạo bởi Python/tool có thể kiểm thử.
- **Không bịa dữ liệu:** thiếu dữ liệu được giữ là `null`, `MISSING`, `INSUFFICIENT_EVIDENCE` hoặc `NOT_APPLICABLE` tùy đúng ngữ nghĩa.
- **Handoff theo schema:** Finance, Risk và Decision trao đổi qua các pack Pydantic có cấu trúc, lưu trong `public.context`.
- **Scope rõ ràng:** rủi ro `CONTRACT` không bị trộn với rủi ro `PORTFOLIO`.
- **Human-in-the-loop:** phê duyệt hợp đồng, phê duyệt giao dịch danh mục và quyền gọi API ngân hàng là ba luồng độc lập.
- **Traceability:** mỗi tool event ghi agent, tool, thời gian, trạng thái và bảng dữ liệu đã đọc/ghi.

## 3. Các thành phần chính

| Thành phần | Công nghệ | Vai trò |
| --- | --- | --- |
| Frontend | Next.js 16, React 19, TypeScript | Chọn hợp đồng, xem dữ liệu, theo dõi agent realtime, xem Decision Dashboard và duyệt precheck |
| API | FastAPI | Nhận request, mở SSE, trả dashboard, xử lý approval |
| Orchestrator | OpenAI Agents SDK + Python | Chạy tuần tự các stage và duy trì `session_id` |
| Finance Agent | LLM + 6 tool tất định | Điều phối phân tích tài chính; không tự tạo số |
| Risk Agent | Rule engine tất định | Đọc rule thật, evidence thật, đánh giá theo scope và che dữ liệu nhạy cảm |
| Decision Agent | LLM + deterministic guards | Tổng hợp ba lý do, chọn sản phẩm từ catalog và tạo yêu cầu precheck |
| Validator Agent | Quality-control gate | Kiểm tra schema/evidence sau từng stage; có thể dừng pipeline và tạo challenge ticket |
| Data layer | Supabase PostgreSQL | Nguồn dữ liệu nghiệp vụ và nơi lưu handoff pack |
| Approval StateStore | JSON state có lock | Lưu đúng yêu cầu approval theo `run_id`, tool và arguments |
| Observability | Event bus, SSE, JSON snapshot | Hiện log realtime và lưu lịch sử run |

Ba agent nghiệp vụ tạo ra giá trị chính là **Finance → Risk → Decision**. Validator là lớp kiểm soát chất lượng xen giữa, không thay thế quyết định nghiệp vụ.

## 4. Một lần chạy được định danh như thế nào

Mỗi lần đánh giá có một `session_id` duy nhất.

```text
session_id
├── contract_id hoặc contract_ids
├── FinanceBatchPack
├── RiskBatchPack
├── DecisionBatchOutput
├── validation reports
├── approval requests
└── realtime events / audit log
```

Agent không truyền toàn bộ dữ liệu tự do cho nhau. Stage sau nhận `session_id`, sau đó đọc pack có thẩm quyền từ `public.context`. Cách này tránh mất dữ liệu, sai schema và khó truy vết khi prompt dài.

## 5. Hai luồng đầu vào

### 5.1 Hợp đồng đã có trong database

1. Người dùng chọn một `contract_id` tại `/teamPack` hoặc Dashboard.
2. Frontend gọi `POST /runs/validated?contract_id=...`.
3. Backend tải dữ liệu Supabase, sau đó giới hạn scope vào đúng hợp đồng đã chọn.
4. Finance dùng contract, order, invoice và transaction liên quan; đồng thời giữ bối cảnh cashflow toàn công ty ở nhánh `portfolio_context`.
5. Risk đánh giá đủ rule theo scope.
6. Decision tạo khuyến nghị cho đúng hợp đồng đó.

Điểm cần nhấn mạnh khi thuyết trình:

- Hệ thống **không chạy lại toàn bộ hợp đồng** khi người dùng đã chọn một `contract_id`.
- Hợp đồng có sẵn không được cộng lần nữa vào cashflow; nếu làm vậy sẽ double-count.
- Nếu điều khoản chỉ nói cần bảo lãnh/tài trợ nhưng không có tỷ lệ, số tiền và `requested_amount`, hệ thống **không dùng fallback 100% giá trị hợp đồng**. Amount tiếp tục là `MISSING`.
- Với hợp đồng `ACTIVE`, output là khuyến nghị quản trị `ONGOING_CONTRACT_REVIEW`, không phải quyết định nhận/từ chối một cơ hội mới.

### 5.2 Hợp đồng mới nhập từ form

1. Payload được kiểm tra schema và preflight tài chính.
2. Hợp đồng mới được thêm vào snapshot của run, chưa được coi là đã nằm sẵn trong cashflow nền.
3. Finance chạy mô phỏng before/after để đo ảnh hưởng của riêng hợp đồng.
4. Risk và Decision dùng cùng `contract_id` vừa nhập.

Với form mới, nếu điều khoản tài trợ thể hiện rõ nhu cầu nhưng không ghi amount/tỷ lệ, code hiện cho phép fallback bằng `100% × contract_value`, đồng thời ghi nguồn là **estimated fallback**. Đây là hành vi riêng của hợp đồng mới, không áp dụng cho hợp đồng đã có trong DB.

## 6. Luồng xử lý end-to-end

```mermaid
sequenceDiagram
    actor User
    participant FE as Next.js
    participant API as FastAPI
    participant F as Finance
    participant V as Validator
    participant R as Risk
    participant D as Decision
    participant S as Approval StateStore

    User->>FE: Chọn contract_id và Bắt đầu đánh giá
    FE->>API: POST /runs/validated?contract_id=...
    API-->>FE: session_id
    FE->>API: GET /runs/{id}/events
    API->>F: Chạy 6 finance tools

    loop Finance ↔ Validator, tối đa 5 lượt
        F->>V: FinanceBatchPack
        alt Finance gate PASS
            V-->>F: PASS — kết thúc vòng kiểm tra Finance
        else Finance gate không PASS
            V-->>F: Handoff challenge ticket về Finance
            F->>F: Sửa kết quả theo challenge ticket
        end
    end
    alt Finance PASS trong 5 lượt
        V->>R: Cho phép Risk stage
        loop Risk ↔ Validator, tối đa 5 lượt
            R->>V: RiskBatchPack
            alt Risk gate PASS
                V-->>R: PASS — kết thúc vòng kiểm tra Risk
            else Risk gate không PASS
                V-->>R: Handoff challenge ticket về Risk
                R->>R: Sửa kết quả theo challenge ticket
            end
        end
        alt Risk PASS trong 5 lượt
            V->>D: Cho phép Decision stage
            loop Decision ↔ Validator, tối đa 5 lượt
                D->>S: Đăng ký exact precheck request nếu đủ điều kiện
                D->>V: DecisionBatchOutput
                alt Decision gate PASS
                    V-->>D: PASS — hoàn tất kiểm tra Decision
                else Decision gate không PASS
                    V-->>D: Handoff challenge ticket về Decision
                    D->>D: Sửa kết quả theo challenge ticket
                end
            end
            alt Decision PASS trong 5 lượt
                V-->>FE: Dashboard result + pending approvals
            else Vẫn sai sau lượt thứ 5
                V-->>FE: BLOCKED_AT_DECISION + challenge tickets
            end
        else Vẫn sai sau lượt thứ 5
            V-->>FE: BLOCKED_AT_RISK + challenge tickets
        end
    else Vẫn sai sau lượt thứ 5
        V-->>FE: BLOCKED_AT_FINANCE + challenge tickets
    end
    User->>API: Duyệt đúng approval_id
    API->>S: pending → approved
    S->>D: Cho chạy đúng tool + arguments đã duyệt
    D-->>FE: score/note và Decision Card cập nhật
```

## 7. Finance Agent — tool xử lý và cách tính

Finance Agent gọi đủ sáu tool. Năm tool phân tích độc lập có thể chạy song song; `prepare_finance_handoff` chỉ chạy sau khi số liệu đã nằm trong run context.

| Tool | Bảng chính | Cách xử lý | Kết quả |
| --- | --- | --- | --- |
| `load_and_validate` | 02–09 | Kiểm tra kiểu dữ liệu, khóa liên kết và field bắt buộc | Validation summary |
| `reconcile_bank` | `07_INVOICES`, `08_BANK_TXN` | Khớp hóa đơn với giao dịch, chống đếm trùng | Confirmed cash, unmatched/suspicious credits |
| `liquidity_funding` | `09_CASHFLOW`, `02_OPC_PROFILE` | Đọc forecast, tính thiếu hụt so với reserve | Funding need theo danh mục |
| `classify_invoice` | `07_INVOICES` | Chia Paid, Open current, Overdue, Not issued | Tổng phải thu theo bucket |
| `margin_analysis` | `06_ORDERS`, `04_CONTRACTS`, `02_OPC_PROFILE`, `05_PRODUCTS` | Tính margin theo order, contract và portfolio | Margin rate, gap, pressure flag |
| `missing_data` | Orders, invoices, transactions | Tìm evidence thiếu hoặc bất nhất | Danh sách yêu cầu bổ sung dữ liệu |
| `prepare_finance_handoff` | `public.context` | Ghép số tool với diễn giải của agent | `FinanceBatchPack` |

### 7.1 Đối chiếu hóa đơn và giao dịch

Một invoice chỉ được khớp với một transaction khi đồng thời thỏa:

```text
invoice.status ∈ {Paid, Open}
transaction.direction = Credit
transaction.txn_status = Normal
transaction.counterparty_id = invoice.customer_id
|transaction.amount - invoice.amount| ≤ 1.000 VND
invoice_id xuất hiện trong transaction.description
```

Sau khi khớp:

```text
confirmed_cash_total = Σ amount của các cặp invoice–transaction đã khớp
```

Góp vốn founder, giao dịch đáng ngờ và credit không gắn được invoice không được tính thành tiền thu công nợ.

### 7.2 Thanh khoản và nhu cầu vốn danh mục

`projected_closing_cash` là forecast lấy trực tiếp từ `09_CASHFLOW`; hệ thống không tự tái tạo số này.

```text
net_operating_flow(month)
    = expected_cash_in(month) - expected_cash_out(month)

reserve_gap(month)
    = max(0, cash_reserve_minimum(month) - projected_closing_cash(month))

portfolio_funding_need
    = max(reserve_gap(month)) trên các tháng đủ dữ liệu
```

Nếu một tháng thiếu `projected_closing_cash`, tháng đó được đưa vào `months_missing_data`, không bị coi là 0.

### 7.3 Phân loại hóa đơn

```text
Overdue = status = Open AND due_date < reference_date
Open current = status = Open AND due_date ≥ reference_date
Paid = status = Paid
Not issued = status = Not issued
```

Mỗi bucket được cộng tổng riêng để Decision không nhầm doanh thu dự kiến với tiền đã thu.

### 7.4 Margin

Cho từng order có đủ revenue và estimated cost:

```text
margin_amount = order_revenue - estimated_cost
margin_rate   = margin_amount / order_revenue
```

Nếu revenue bằng 0 thì `margin_rate = 0`; nếu revenue/cost thiếu thì order được đánh dấu thiếu dữ liệu thay vì điền 0.

```text
portfolio_margin_rate
    = (Σ order_revenue - Σ estimated_cost) / Σ order_revenue

margin_gap = portfolio_margin_rate - target_gross_margin
margin_pressure_flag = portfolio_margin_rate < target_gross_margin
```

`committed_margin_rate` chỉ lấy order có trạng thái `Delivered` hoặc `In progress`.

Ba khái niệm margin phải được giữ riêng:

- `expected_gross_margin_rate`: biên kỳ vọng của toàn hợp đồng từ `04_CONTRACTS`.
- `allocated_order_estimated_margin_rate`: biên ước tính của các order đã phân bổ.
- `actual_margin_rate`: biên thực tế; hiện có thể `null` vì nguồn dữ liệu chưa cung cấp execution actual đầy đủ.

### 7.5 What-if cho hợp đồng mới

Nếu đọc được lịch thanh toán và tổng tỷ lệ xấp xỉ 100%, hệ thống dùng lịch đó. Nếu không, lịch mặc định là `30% advance / 50% delivery / 20% acceptance` và được ghi rõ là assumption.

```text
total_cost = contract_value × (1 - gross_margin)
total_margin = contract_value - total_cost
milestone_inflow = contract_value × milestone_percentage
```

Chi phí được rải đều từ tháng bắt đầu đến tháng giao hàng:

```text
monthly_net = monthly_inflow - monthly_outflow
cumulative_contract_cash(t) = Σ monthly_net từ đầu đến tháng t
peak_contract_cash_deficit = max(0, -min(cumulative_contract_cash))
```

Khi chồng lên cashflow nền:

```text
projected_closing_after(t)
    = projected_closing_before(t) + cumulative_contract_delta(t)

additional_funding_need
    = max_reserve_gap_after - max_reserve_gap_before
```

## 8. Finance Pack và ranh giới dữ liệu

Finance Pack tách ba nhánh quan trọng:

```text
finance_details
├── contract_finance
│   ├── contract_economics
│   ├── order_allocation
│   ├── execution_finance
│   ├── invoice_metrics
│   └── funding_need
├── portfolio_context
│   ├── projected_closing_cash
│   ├── cash_reserve_minimum
│   └── maximum_reserve_gap
└── governance_context
    └── contract_final_action_approval_threshold
```

Nhờ đó, Decision không được lấy `portfolio_funding_need` hoặc `contract_value` điền thay cho số tiền vay/bảo lãnh riêng của hợp đồng.

Thứ tự tìm số tiền đề nghị:

1. `credit_profile.requested_amount` nếu credit case tham chiếu chính xác `contract_id`.
2. Nếu không có credit profile gắn hợp đồng: dùng `requested_amount`/amount từ chính điều khoản hợp đồng.
3. Với hợp đồng mới: có thể dùng peak cash deficit hoặc fallback đã được ghi nguồn.
4. Không đủ căn cứ: giữ `null/MISSING`.

Nếu credit profile đã tồn tại nhưng thiếu amount, hệ thống không rơi xuống amount khác để che mất dữ liệu thiếu.

## 9. Risk Agent — rule engine, evidence và scope

Risk Agent đọc rule động từ `13_RISK_RULES`; threshold không nằm cứng trong prompt. Cú pháp hỗ trợ:

```text
<metric> <operator> <number | boolean | another_metric>
```

Operator hỗ trợ: `>`, `>=`, `<`, `<=`, `=`.

| Rule | Scope | Metric có thẩm quyền | Cách tính/đọc |
| --- | --- | --- | --- |
| RR-001 Transaction anomaly | `CONTRACT` và `PORTFOLIO` | `08_BANK_TXN.transaction_risk_score` | Lấy score lớn nhất trong đúng tập transaction của scope |
| RR-002 Cash reserve breach | `PORTFOLIO` | Cashflow context | So `projected_closing_cash` với `cash_reserve_minimum` |
| RR-003 Margin below target | `CONTRACT` | `04_CONTRACTS.gross_margin` | Dùng expected margin toàn hợp đồng; không dùng allocated/actual thay thế |
| RR-004 External document release | `CONTRACT` | Document evidence | Chỉ áp dụng khi run có hành động gửi tài liệu đối tác |
| RR-005 Large financial decision | `CONTRACT` | Contract requested amount | Đánh giá amount riêng của hợp đồng; có thể tạo approval gate |
| RR-006 Recommendation confidence | `CONTRACT` | Banking recommendation | Chỉ áp dụng khi recommendation đã tồn tại và có confidence score |
| RR-007 Late delivery | `CONTRACT` | `06_ORDERS` | `reference_date - due_date` cho order chưa hoàn thành |

Các ngưỡng ví dụ trong bộ rule hiện tại là `transaction_risk_score >= 85`, `gross_margin < 0.28`, `requested_amount > 300.000.000`, `confidence_score < 0.65`, `delivery_delay_days > 7`. Giá trị vận hành cuối cùng luôn được đọc từ bảng rule.

### 9.1 Trạng thái của một rule

| Trạng thái | Ý nghĩa |
| --- | --- |
| `TRIGGERED` | Có evidence và điều kiện đúng |
| `NOT_TRIGGERED` | Có evidence và điều kiện sai |
| `INSUFFICIENT_EVIDENCE` | Rule áp dụng nhưng thiếu evidence |
| `NOT_APPLICABLE` | Không có đối tượng/hành động khiến rule áp dụng |
| `RULE_CONFIGURATION_ERROR` | Rule hoặc mapping evidence không hợp lệ |
| `RULE_INACTIVE` | Rule bị vô hiệu hóa bởi nguồn quản trị, nếu schema hỗ trợ |

Applicability luôn được kiểm tra trước. Ví dụ, không có transaction liên kết với hợp đồng thì RR-001 `CONTRACT` là `NOT_APPLICABLE`, không phải mặc định `NOT_TRIGGERED`.

### 9.2 Kết luận Risk Pack

```text
risk_assessment_status = INCOMPLETE
    nếu có INSUFFICIENT_EVIDENCE hoặc RULE_CONFIGURATION_ERROR

review_priority
    = severity cao nhất trong triggered + unresolved
```

Nếu assessment chưa hoàn thành và priority tính ra `CRITICAL`, hệ thống giới hạn `review_priority` ở `HIGH`: đây là mức ưu tiên bổ sung dữ liệu, không phải kết luận rủi ro Critical.

Hệ thống chủ động đặt:

```json
{
  "overall_risk_level": null,
  "highest_contract_triggered_severity": "...",
  "highest_portfolio_triggered_severity": "..."
}
```

Lý do là không được gộp một anomaly toàn doanh nghiệp thành rủi ro của riêng hợp đồng.

### 9.3 Alert và data masking

- Alert cũ trong `14_ALERTS` được ghép bằng `related_record` hoặc loại rủi ro tương đương.
- Rule đã trigger nhưng chưa có alert tương ứng sẽ tạo `proposed_alert`, không tự ghi đè dữ liệu nguồn.
- `15_DATA_CLASS` và `16_MASKING_EXAMPLES` điều khiển việc che/token hóa identifier và giá trị nhạy cảm trước khi handoff/log.

## 10. Decision Agent — cách tạo khuyến nghị

Decision Agent đọc:

- Finance Pack và Risk Pack từ `public.context`;
- credit case từ `10_CREDIT_PROFILE`;
- toàn bộ catalog từ `11_BANK_PRODUCTS`.

Agent phải tạo đúng ba lý do:

1. **Tài chính hợp đồng và năng lực tài chính OPC**.
2. **Rủi ro/hồ sơ**, phân biệt `CONTRACT` với `PORTFOLIO`.
3. **Product fit**, nêu sản phẩm đã xét và điều kiện phù hợp/không phù hợp.

Sau phần suy luận của LLM, deterministic guards kiểm tra lại:

- `capital_need` phải đúng bằng amount có thẩm quyền.
- Product ID/name phải tồn tại đúng trong catalog.
- `requested_amount >= product.minimum_amount`.
- Risk status/priority phải khớp Risk Pack.
- Score/note chỉ được lấy từ StateStore sau precheck đã thực thi.

### 10.1 Hợp đồng ACTIVE và chưa ACTIVE

**ACTIVE:** luôn là review quản trị, `accept_opportunity = null`, output không tự biến thành approve/reject cơ hội mới. Risk `INCOMPLETE` dẫn tới `NEED_MORE_DATA` và chưa tạo precheck request.

**Không ACTIVE / cơ hội mới:** Risk vẫn được trình bày đầy đủ nhưng không chặn việc tạo một request precheck có human gate nếu amount, loại hình và sản phẩm đã đủ. Việc tạo request chỉ để thu thập kết quả kiểm tra, không đồng nghĩa chấp nhận hợp đồng.

RR-003 có chính sách riêng:

- Hợp đồng mới/non-ACTIVE: có thể dẫn tới `TEMPORARY_REJECT_RISK` để rà soát giá/chi phí.
- Hợp đồng ACTIVE: tạo action rà soát pricing/cost, không tự ép `RECOMMEND_HOLD`.

## 11. Chọn sản phẩm ngân hàng

Tool `list_bank_products` chỉ trả catalog thật; nó không tự chọn. Decision Agent so sánh:

```text
ngữ nghĩa payment_terms
+ requested_amount
+ minimum_amount
+ target_segment
+ tenor
+ collateral
+ rate / processing fee
+ automation_level
+ fit_note
```

Loại nhu cầu được hỗ trợ:

- `PERFORMANCE_BOND`
- `TRADE_FINANCE`
- `WORKING_CAPITAL`
- `RECEIVABLE_FINANCING`

Nếu nhận diện được nhu cầu nhưng không có sản phẩm phù hợp, Decision trả `NO_SUITABLE_PRODUCT`. Nếu amount là `null`, hệ thống không được chọn sản phẩm cuối cùng và không được tạo precheck request.

## 12. Human-gated bank API

Có ba tool precheck:

| Tool | Loại hồ sơ | Arguments được khóa |
| --- | --- | --- |
| `precheck_performance_bond` | Bảo lãnh thực hiện | `contract_id`, `amount` |
| `precheck_trade_finance` | L/C / tài trợ thương mại | `contract_id`, `supplier_docs`, `amount` |
| `precheck_micro_credit` | Vốn lưu động | `contract_id`, `amount`, `receivable_list` |

Fingerprint approval được tạo từ:

```text
SHA-256(contract_id + tool_name + canonical JSON(arguments))
```

State machine:

```mermaid
stateDiagram-v2
    [*] --> pending: Đủ điều kiện, đăng ký request
    pending --> rejected: Người dùng từ chối
    pending --> approved: Người dùng duyệt
    approved --> executing: Claim độc quyền
    executing --> executed: Có score + note
    executing --> failed: Lỗi adapter/API
    failed --> approved: Duyệt retry cùng request
```

Một continuation chỉ được chạy nếu `contract_id`, tool và arguments giống chính xác request đã duyệt. Kết quả `executed` được cache; bấm duyệt lặp lại không được tạo lần gọi thứ hai.

### Ba approval flow không được trộn

| Approval flow | Dùng cho |
| --- | --- |
| `portfolio_transaction_approval` | Giao dịch portfolio bị RR-001 chỉ ra |
| `contract_final_action_approval` | Hành động cuối với hợp đồng vượt ngưỡng governance |
| `external_api_submission_approval` | Quyền gọi đúng bank precheck tool |

## 13. Eligibility score được tính thế nào

`eligibility_score` là kết quả của adapter precheck, **không phải điểm Risk và không phải điểm do Decision Agent tự tính**.

Adapter demo hiện tại:

| Precheck | Score gốc | Logic hiện tại |
| --- | --- | --- |
| Performance bond | `0.63` | Kết quả demo cố định, note yêu cầu xác nhận hợp đồng và cashflow buffer |
| Trade finance | `0.56` | Kết quả demo cố định, note thiếu xác nhận nhà cung cấp |
| Micro credit | `50` | Không có receivable list |
| Micro credit | `65` | Amount > 300 triệu |
| Micro credit | `82` | Có receivable list và amount ≤ 300 triệu |

Micro credit dùng điều kiện eligible `score >= 70`. Hai adapter performance bond/trade finance đang trả boolean `eli` riêng cùng score thang `0–1`; vì vậy không nên tự suy eligible bằng cách nhìn score hiển thị.

Frontend chuẩn hóa để trình bày thống nhất trên thang `0–1`:

```text
display_score = score > 1 ? score / 100 : score
display_score = clamp(display_score, 0, 1)
```

Ví dụ: `63` và `0.63` đều hiển thị `0.63 / 1`.

Đây là điểm cần chuẩn hóa tiếp khi nối API ngân hàng thật: mọi adapter nên công bố rõ score scale và eligibility threshold trong API contract.

## 14. Dữ liệu Supabase

Trang `/teamPack` là trình xem read-only cho 26 bảng allowlist; browser không nhận database credentials và không gửi SQL tùy ý.

| Nhóm | Bảng |
| --- | --- |
| Hồ sơ gốc | `01_DATASET_GUIDE`, `02_OPC_PROFILE`, `03_CUSTOMERS`, `04_CONTRACTS`, `05_PRODUCTS` |
| Vận hành tài chính | `06_ORDERS`, `07_INVOICES`, `08_BANK_TXN`, `09_CASHFLOW`, `10_CREDIT_PROFILE`, `11_BANK_PRODUCTS` |
| Quyết định và risk | `12_DECISIONS`, `13_RISK_RULES`, `14_ALERTS`, `15_DATA_CLASS`, `16_MASKING_EXAMPLES` |
| Metadata/governance | `17_DATA_DICTIONARY` đến `26_RUNTIME_LOG_SCHEMA` |

`public.context` là bảng kỹ thuật của workflow, không phải một trong 26 bảng nghiệp vụ trình bày ở Team Pack.

## 15. Realtime logs và khả năng truy vết

Mỗi event có tối thiểu:

```json
{
  "run_id": "79",
  "seq": 12,
  "ts": "...",
  "type": "tool_started",
  "agent": "Risk_Agent",
  "tool_name": "process_risk_context",
  "status": "running",
  "data_sources": [
    {"label": "13_RISK_RULES", "name": "risk_rule", "access": "read"}
  ]
}
```

Log được stream qua SSE tới trang `/agent` và ghi bền vào:

```text
logs/agent_runs/{run_id}.json
```

Approval state được lưu riêng tại:

```text
data/pending_states/{run_id}.json
```

Ghi file dùng temporary file rồi replace; approval có cả async lock và process file lock để giảm race condition.

## 16. Ba màn hình chính

### `/teamPack` — Kho dữ liệu

- Hiển thị dữ liệu thật của 26 bảng Supabase.
- Chọn hợp đồng từ `04_CONTRACTS`.
- Giữ `contract_id` làm context và chuyển sang trang Agent.
- Không phải công cụ sửa database.

### `/agent` — Agent workspace

- Theo dõi Finance, Validator, Risk và Decision theo thời gian thực.
- Hiện tool đang chạy và bảng/store mà tool đọc hoặc ghi.
- Giữ log lịch sử khi reload bằng snapshot theo `run_id`.

### `/dashboard` — Decision Dashboard

- Danh sách hợp đồng và Decision Card.
- Chỉ hiện rule `CONTRACT` trong phần rủi ro của hợp đồng.
- Rule/alert `PORTFOLIO` được đưa vào **Business health**.
- Khu vực **Human-gated bank API** hiển thị pending/executed precheck và nút duyệt/từ chối.
- Eligibility score hiển thị theo thang `0–1`.

## 17. API chính

| Method | Endpoint | Mục đích |
| --- | --- | --- |
| `GET` | `/dashboard` | Tải contracts, metrics và approvals trong một request |
| `GET` | `/data-catalog/tables` | Danh sách bảng cho Team Pack |
| `GET` | `/data-catalog/contracts` | Danh sách hợp đồng để chọn |
| `GET` | `/data-catalog/tables/{table}` | Đọc toàn bộ bảng allowlist |
| `POST` | `/finance/preflight` | Kiểm tra form mới trước khi chạy |
| `POST` | `/runs/validated?contract_id=...` | Chạy pipeline cho một hợp đồng DB |
| `POST` | `/runs/validated` + body | Chạy pipeline cho hợp đồng mới |
| `GET` | `/runs/{id}/events` | SSE event của một run |
| `GET` | `/runs/{id}/detail` | Finance, Risk, Decision và trace chi tiết |
| `GET` | `/runs/{id}/approvals` | Danh sách approval |
| `POST` | `/runs/{id}/approvals/{approval_id}?approved=true` | Duyệt và thực thi exact precheck |

## 18. Cấu trúc thư mục quan trọng

```text
MIS/
├── app/
│   ├── Agent/                 # Agent factories, orchestrator, hooks, event bus
│   ├── tools/
│   │   ├── FinanceAgent/      # Công thức tài chính
│   │   ├── RiskAgent/         # Rule engine, evidence, masking
│   │   └── DecisionAgent/     # Product catalog và precheck tools
│   ├── service/               # Guards, approval, pipeline, data catalog
│   ├── schema/                # Pydantic contracts giữa các stage
│   ├── database/              # PostgreSQL repository và context store
│   └── api.py                 # FastAPI routes
├── fe/
│   ├── app/agent/             # Realtime Agent workspace
│   ├── app/teamPack/          # Supabase data viewer
│   └── components/ui/dashboard/
│       └── contract-approval-workspace.tsx
├── data/pending_states/       # Human approval state
├── logs/agent_runs/           # Realtime event snapshots
└── tests/                     # Unit/integration policy tests
```

## 19. Chạy hệ thống local

Backend cần các biến môi trường chính:

```bash
OPENAI_API_KEY=...
OPENAI_MODEL=...
SUPABASE_PASSWORD=...
SUPABASE_DB_HOST=...
SUPABASE_DB_PORT=6543
SUPABASE_DB_USER=...
SUPABASE_DB_NAME=postgres
CORS_ORIGINS=http://localhost:3000
```

Frontend cần:

```bash
NEXT_PUBLIC_API_URL=http://localhost:8080
```

Khởi động backend:

```bash
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.api:app --reload --host 0.0.0.0 --port 8080
```

Khởi động frontend:

```bash
cd fe
npm install
npm run dev
```

Kiểm thử:

```bash
pytest
cd fe && npm run lint && npm run build
```

Không đưa password, service-role key hoặc database connection string vào frontend.

## 20. Kịch bản thuyết trình 7 phút

### Phút 0–1: Nêu vấn đề

“Một hợp đồng không chỉ cần đọc nội dung. Ta phải nối nó với order, invoice, giao dịch ngân hàng, cashflow, rule rủi ro và sản phẩm tài chính. Hệ thống này biến các nguồn rời rạc thành một quyết định có bằng chứng.”

### Phút 1–2: Trình bày kiến trúc

Mở sơ đồ tổng thể và nhấn mạnh:

- Supabase là nguồn dữ liệu có thẩm quyền.
- Finance → Risk → Decision là ba lớp nghiệp vụ.
- Validator là cổng QC.
- `session_id` và các pack tạo chuỗi truy vết.

### Phút 2–3: Demo Team Pack

Chọn `04_CONTRACTS`, chọn một hợp đồng, chỉ ra đúng row đang được highlight rồi bấm **Bắt đầu đánh giá**.

### Phút 3–4: Demo Agent logs

Cho thấy tool Finance đang đọc invoice/transaction, Risk đang đọc rule/alert và Decision đang đọc catalog. Nhấn mạnh số được tool tính, không phải LLM đoán.

### Phút 4–5: Giải thích công thức

Dùng ba công thức dễ nhớ:

```text
margin = revenue - cost
reserve_gap = max(0, reserve - closing_cash)
funding_need = max(reserve_gap)
```

Sau đó giải thích what-if chỉ chạy cho hợp đồng mới để tránh double-count hợp đồng có sẵn.

### Phút 5–6: Demo Dashboard

Chỉ rõ:

- Risk hợp đồng nằm trong Decision Card.
- Risk hệ thống nằm ở Business health.
- Missing evidence không bị biến thành risk level giả.

### Phút 6–7: Demo human gate

Bấm duyệt một precheck và nói: “Con người không duyệt chung chung; họ duyệt đúng contract, đúng tool và đúng amount. Chỉ sau đó adapter mới trả score/note.”

## 21. Điểm mạnh và giới hạn hiện tại

### Điểm mạnh

- Số liệu và rule được xử lý tất định, có test.
- Một hợp đồng được đánh giá theo scope riêng nhưng vẫn thấy sức khỏe doanh nghiệp.
- Không biến missing evidence thành kết luận risk giả.
- Có human gate và chống thực thi lặp.
- Realtime log cho thấy agent đang dùng tool và nguồn nào.
- Có thể xử lý cả hợp đồng DB và form mới.

### Giới hạn cần nói trung thực

- Precheck hiện là adapter demo tất định, chưa phải kết nối ngân hàng production.
- Score scale giữa các adapter chưa đồng nhất; frontend đang chuẩn hóa hiển thị về `0–1`.
- `actual_margin_rate` có thể chưa có vì nguồn execution actual chưa đầy đủ.
- `document_sent_to_partner` cần nguồn nghiệp vụ có thẩm quyền nếu muốn RR-004 áp dụng rộng hơn.
- Credit profile hiện liên kết hợp đồng bằng `CON-...` trong `collateral_or_basis`; production nên có cột `contract_id` hoặc bảng quan hệ riêng.
- Approval StateStore hiện là file local; môi trường nhiều server nên chuyển sang durable shared store có transaction/locking tập trung.
- Trước production cần rà lại RLS, authentication, authorization, secrets và CORS theo nguyên tắc least privilege.

## 22. Câu kết cho bài thuyết trình

> Đây không phải một chatbot đọc hợp đồng. Đây là một governed agentic workflow: dữ liệu có nguồn, phép tính có công thức, rule có scope, quyết định có guard, hành động nhạy cảm có con người phê duyệt và toàn bộ quá trình có thể truy vết.

## 23. File nguồn nên mở khi cần giải thích sâu

- Pipeline: [`app/Agent/validated_pipeline.py`](app/Agent/validated_pipeline.py)
- Finance tools: [`app/tools/FinanceAgent/`](app/tools/FinanceAgent/)
- Risk engine: [`app/tools/RiskAgent/BuildRiskReport.py`](app/tools/RiskAgent/BuildRiskReport.py)
- Decision guards: [`app/service/decision_guard.py`](app/service/decision_guard.py)
- Human approval: [`app/Agent/state_store.py`](app/Agent/state_store.py)
- Precheck adapters: [`app/tools/DecisionAgent/PrecheckAPI.py`](app/tools/DecisionAgent/PrecheckAPI.py)
- Tool observability: [`app/Agent/hooks.py`](app/Agent/hooks.py)
- API: [`app/api.py`](app/api.py)
- Dashboard: [`fe/components/ui/dashboard/contract-approval-workspace.tsx`](fe/components/ui/dashboard/contract-approval-workspace.tsx)
- Team Pack: [`fe/app/teamPack/team-pack-workspace.tsx`](fe/app/teamPack/team-pack-workspace.tsx)
