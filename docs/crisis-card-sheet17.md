# Crisis Card theo sheet 17

Bốn loại thay đổi trong `17_CRISIS_CARD_TEMPLATE` đã chạy được trọn luồng
Planner → Finance → Risk → Decision. Tài liệu này ghi mapping và case chạy mẫu
trên hợp đồng CON-005 của TeamPack v3.

## Mapping

| crisis_field | scope | trường bị đổi | ai tính lại |
| --- | --- | --- | --- |
| `deadline_change` | `CONTRACT` | `contract.end_date` | Risk, Decision |
| `deadline_change` | `REMAINING_ORDERS`, `SPECIFIC_ORDERS` | `orders.due_date` | Risk, Decision |
| `cost_change` | `CONTRACT`, `REMAINING_ORDERS`, `SPECIFIC_ORDERS` | `orders.estimated_cost` | `margin_analysis`, `liquidity_funding` |
| `cost_change` | `SPECIFIC_CASHFLOW_MONTHS` | `cashflow.direct_cost` | `liquidity_funding` |
| `payment_change` | `UNPAID_INVOICES`, `SPECIFIC_INVOICES` | `invoice.due_date` | `liquidity_funding` |
| `payment_change` | `CONTRACT` | `contract.payment_terms` | `payment_terms_mapping` |
| `finance_condition_change` | `BANK_PRODUCT` | `collateral_ratio`, `annual_rate_or_fee`, `processing_fee_rate`, `minimum_amount` | Decision |
| `finance_condition_change` | `CREDIT_PROFILE` | `requested_amount`, `tenor`, `eligibility_score`, `collateral_or_basis` | Decision |

`scope_change` (dòng thứ năm của sheet) chưa làm.

## Bốn case mẫu trên CON-005

Nhập thẳng vào ô chat của Crisis Card:

```text
CON-005:
- lùi tiến độ hợp đồng 10 ngày
- implementation cost tăng 15%
- thanh toán chậm 30 ngày
- collateral ratio của BANKPROD-003 tăng 5 điểm phần trăm
```

Planner tạo bốn change rồi chờ xác nhận. Sau khi bấm xác nhận:

| change | trước | sau |
| --- | --- | --- |
| `contract:CON-005:end_date` | 2026-12-31 | 2027-01-10 |
| `order:ORD-007:estimated_cost` | 568.000.000 | 653.200.000 |
| `invoice:INV-006:due_date` | 2026-10-15 | 2026-11-14 |
| `BANKPROD-003.collateral_ratio` | 0.25 | 0.30 |

Hóa đơn lùi sang tháng sau nên 800.000.000 đồng cash-in chuyển từ `2026-10`
sang `2026-11`; `projected_closing_cash`, `reserve_gap` và `funding_need` được
tính lại theo đó.

## Điều kiện tài trợ đi tới Decision bằng cách nào

`finance_condition_change` không đi qua calculator Finance. Nó ghi đè hai section
trong snapshot của scenario:

```text
finance_pack.baseline_inputs.bank_products
finance_pack.baseline_inputs.credit_profiles
```

Khi chạy Risk và Decision, `activate_scenario_overrides` công bố các dòng này
run-local, nên `list_bank_products`, `build_product_financing_scenarios` và các
guard của Decision đều đọc cùng một điều kiện. Bảng `bank_product` và
`credit_profile` trong database không bị sửa.

Cùng cơ chế đó công bố `orders` và `contracts` của scenario, nhờ vậy Risk chấm
`delivery_delay_days` theo lịch giao mới thay vì lịch gốc trong database.

Quy ước đơn vị: tỷ lệ và lãi/phí lưu ở dạng 0-1. `PERCENTAGE_POINTS` là thay đổi
tuyệt đối (0.25 → 0.30), `PERCENT` là thay đổi tương đối (0.25 → 0.2625).

## Chạy lại bằng test

```bash
python -m pytest tests/test_crisis_card_sheet17.py -v
```

Mọi số trong file test lấy nguyên từ TeamPack v3, nên đây cũng là bộ ví dụ chuẩn
cho từng dòng của sheet 17.
