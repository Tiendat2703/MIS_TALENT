# 5. Cơ sở lý luận và cơ chế Data Masking

## 5.1. Mục tiêu

Cơ chế ẩn danh dữ liệu (Data Masking) được xây dựng nhằm bảo vệ dữ liệu nhạy cảm của
OPC trong suốt vòng đời xử lý của hệ thống đa tác nhân, đồng thời vẫn bảo đảm giá trị
phân tích và khả năng kiểm toán. Cụ thể, cơ chế hướng tới ba mục tiêu:

Thứ nhất, bảo vệ các dữ liệu trọng yếu như dòng tiền, biên lợi nhuận, số vốn đề nghị
và định danh khách hàng hoặc đối tác, tránh để lộ giá trị gốc ra ngoài phạm vi thực
sự cần thiết khi dữ liệu được bàn giao giữa các tác nhân, hiển thị trên giao diện,
hoặc ghi vào nhật ký.

Thứ hai, duy trì giá trị nghiệp vụ của dữ liệu sau khi ẩn danh. Dữ liệu bị che vẫn
phải bảo toàn khả năng liên kết và đối soát, để các tác nhân Risk và Decision tiếp
tục làm việc chính xác trên dữ liệu đã được bảo vệ.

Thứ ba, cung cấp bằng chứng phục vụ kiểm toán và giải trình. Mỗi thao tác che dữ liệu
đều để lại dấu vết có cấu trúc, ghi nhận trường nào được che, thuộc lớp phân loại
nào và giá trị sau khi che.

Nguyên tắc xuyên suốt là chỉ để lộ mức dữ liệu tối thiểu cần thiết. Mức xử lý của mỗi
trường không do người phát triển tự quyết định mà tuân theo chính sách phân loại dữ
liệu do Ban Tổ chức ban hành trong bảng 20_DATA_CLASS thuộc Team Pack.

## 5.2. Cơ sở lựa chọn phương pháp

Thiết kế Data Masking dựa trên các nguyên tắc nền tảng của bảo mật dữ liệu:

Nguyên tắc phơi nhiễm tối thiểu (least exposure): mỗi thành phần chỉ tiếp cận dữ liệu
ở mức tối thiểu phục vụ nhiệm vụ của nó; dữ liệu nhạy cảm được che tại điểm dữ liệu
rời khỏi phạm vi tin cậy nội bộ.

Nguyên tắc tối thiểu hóa dữ liệu (data minimization): không truyền và không lưu nhiều
hơn mức cần thiết. Đối với dữ liệu bí mật, hệ thống chỉ ghi nhận tên trường và sự
kiện truy cập thay vì ghi lại giá trị gốc.

Nguyên tắc ranh giới tin cậy (trust boundary): việc che dữ liệu được đặt tại các ranh
giới xác định, cụ thể là khi Risk Agent kết xuất bản tin bàn giao và khi dữ liệu được
đưa ra hiển thị. Ranh giới với dịch vụ ngoại vi được trình bày riêng tại Mục 6.

Nguyên tắc điều khiển theo chính sách: cách che của từng trường được suy ra từ mức
phân loại quy định trong 20_DATA_CLASS, không cài đặt cứng theo cảm tính. Nhờ đó,
chính sách phân loại là nguồn tham chiếu duy nhất, và khi chính sách thay đổi thì
hành vi che dữ liệu thay đổi tương ứng.

Nguyên tắc bảo đảm khả năng kiểm toán: đối với dữ liệu định danh, hệ thống sử dụng cơ
chế token hóa tất định, trong đó cùng một giá trị đầu vào luôn sinh ra cùng một token.
Cách làm này vừa che được giá trị gốc, vừa giữ được khả năng đối soát giữa các bản
ghi.

## 5.3. Phân loại dữ liệu theo 20_DATA_CLASS

Toàn bộ dữ liệu của hệ thống được phân thành sáu lớp theo bảng 20_DATA_CLASS. Đây là
chính sách do Ban Tổ chức ban hành và là căn cứ duy nhất để hệ thống xác định mức bảo
vệ tương ứng:

| Lớp phân loại | Ví dụ trường dữ liệu | Ý nghĩa |
|---|---|---|
| public | service_id, province, industry | Metadata công khai, không nhạy cảm |
| internal | order_id, contract_id, status | Dữ liệu vận hành nội bộ |
| confidential | contract_value, cashflow, eligibility_score | Bí mật kinh doanh |
| restricted | company_id, customer_id, account_id, counterparty_id | Định danh cần được bảo vệ |
| restricted-secret | access_token, api_key, biometric reference | Bí mật và thông tin xác thực |
| context-dependent | ghi chú hợp đồng, phiếu hỗ trợ, tệp tải lên | Văn bản tự do có thể chứa dữ liệu cá nhân |

Mức độ nhạy cảm tăng dần từ trên xuống, và mỗi lớp gắn với một bộ quy tắc riêng cho
ba khía cạnh: điều kiện gửi ra dịch vụ ngoại vi, cách thức che dữ liệu, và cách ghi
nhật ký. Chi tiết được trình bày trong ma trận tại mục 5.6.

Trong hệ thống, thành phần Masker nạp bảng phân loại này khi khởi tạo và xây dựng ánh
xạ từ tên trường sang lớp phân loại dựa trên cột ví dụ trường của chính sách. Do một
số tên trường nội bộ khác với tên ví dụ trong chính sách, chẳng hạn chính sách dùng
cashflow trong khi hệ thống dùng projected_closing_cash, một lớp ánh xạ tương đương
được bổ sung để bảo đảm các trường tài chính nhạy cảm luôn được xếp đúng vào lớp
confidential.

## 5.4. Các kỹ thuật ẩn danh và kỹ thuật được áp dụng

Có nhiều kỹ thuật ẩn danh dữ liệu khác nhau. Bảng dưới đây trình bày các kỹ thuật phổ
biến kèm trạng thái áp dụng trong hệ thống, làm cơ sở cho phần giới hạn tại mục 5.7:

| Kỹ thuật | Mô tả | Trạng thái |
|---|---|---|
| Field Suppression / Redaction | Thay toàn bộ giá trị bằng nhãn cố định như [CONFIDENTIAL_VALUE] hoặc [SECRET] | Áp dụng |
| Deterministic Tokenization | Thay định danh bằng token tất định sinh từ hàm băm, cùng đầu vào cho cùng token | Áp dụng |
| Partial Masking | Chỉ che một phần và giữ lại vài ký tự cuối, ví dụ CUS-***005 | Chưa áp dụng |
| Generalization / Rounding | Làm tròn hoặc gộp giá trị số để giảm độ chính xác thay vì che hoàn toàn | Chưa áp dụng |

Hệ thống áp dụng hai kỹ thuật, được lựa chọn với lý do cụ thể như sau.

Kỹ thuật Field Suppression được áp dụng cho lớp confidential và lớp restricted-secret.
Các giá trị số bí mật như dòng tiền, biên lợi nhuận và số vốn đề nghị được thay bằng
nhãn [CONFIDENTIAL_VALUE]; thông tin bí mật và xác thực được thay bằng nhãn [SECRET].
Redaction được lựa chọn vì đây là phương pháp một chiều tuyệt đối: bản tin sau khi che
không còn chứa giá trị gốc và không thể suy ngược.

Kỹ thuật Deterministic Tokenization được áp dụng cho lớp restricted. Các định danh
được thay bằng token có dạng TOK-<tiền tố>-<mã băm>, trong đó mã băm là một đoạn của
giá trị băm SHA-256 tính từ giá trị gốc, còn tiền tố phản ánh loại trường, ví dụ CUS
cho khách hàng hoặc ACC cho tài khoản. Do token mang tính tất định, cùng một thực thể
luôn tương ứng với cùng một token, nhờ đó các tác nhân Risk và Decision vẫn có thể đối
soát và nhóm dữ liệu theo thực thể mà không bao giờ tiếp cận giá trị gốc. Về bản chất,
đây là hình thức pseudonymization dựa trên hàm băm một chiều.

Các lớp internal và public không bị che nhằm không làm mất giá trị phân tích, phù hợp
với quy định của chính sách.

## 5.5. Quy trình che dữ liệu và bằng chứng kiểm toán

Việc che dữ liệu được thực thi tại điểm kết xuất của Risk Agent, tức là tại ranh giới
dữ liệu rời khỏi bước tính toán nội bộ để được bàn giao hoặc hiển thị. Các trường được
che bao gồm giá trị quan sát trong từng đánh giá quy tắc rủi ro, bản ghi liên quan
trong mỗi cảnh báo, và các định danh xuất hiện dưới dạng văn bản trong trường nguồn dữ
liệu cũng như mã hợp đồng.

Quy trình xử lý là tất định và được thực hiện hoàn toàn bằng mã nguồn, không phụ thuộc
vào mô hình ngôn ngữ, gồm bốn bước. Trước hết, hệ thống nạp chính sách phân loại từ
bảng 20_DATA_CLASS. Tiếp theo, mỗi trường được tra cứu để xác định lớp phân loại. Sau
đó, hệ thống áp dụng kỹ thuật che tương ứng với lớp phân loại. Cuối cùng, mỗi trường
được che được ghi nhận vào danh sách bằng chứng, kèm tên trường, lớp phân loại và giá
trị sau khi che.

Kết quả được đóng gói thành cấu trúc tóm tắt che dữ liệu trong bản tin bàn giao của
Risk Agent, gồm trạng thái đã che, danh sách các trường đã che, và nguồn chính sách áp
dụng được ghi nhận là 20_DATA_CLASS. Cấu trúc này là bằng chứng phục vụ nhật ký vận
hành: mỗi phiên chạy đều để lại danh sách các trường đã được ẩn danh gắn với nguồn
chính sách tương ứng.

## 5.6. Ma trận che dữ liệu

Ma trận dưới đây ánh xạ trực tiếp từ chính sách 20_DATA_CLASS, giữ nguyên các quy định
về điều kiện gửi ra dịch vụ ngoại vi, cách che và cách ghi log, sang cách hệ thống
hiện thực và ví dụ giá trị sau khi che:

| Lớp | Điều kiện gửi API ngoại vi | Cách che theo chính sách | Kỹ thuật hệ thống áp dụng | Ví dụ giá trị sau che | Quy định ghi log |
|---|---|---|---|---|---|
| public | Cho phép khi liên quan | Không yêu cầu | Giữ nguyên | Ho Chi Minh | Được ghi giá trị |
| internal | Chỉ trường tối thiểu | Dùng mã thay thế | Giữ nguyên; định danh trong văn bản được token hóa | CON-004 | Ghi mã tham chiếu, không ghi toàn bộ bản ghi |
| confidential | Cần mục đích và ủy quyền | Làm tròn, mã hóa hoặc token hóa | Redaction | [CONFIDENTIAL_VALUE] | Ghi sự kiện truy cập và danh sách trường, không ghi giá trị |
| restricted | Không gửi giá trị gốc qua ranh giới tin cậy | Token hóa tất định | Deterministic Tokenization | TOK-CUS-3A9F1C22 | Chỉ ghi dạng đã che |
| restricted-secret | Không đưa vào prompt hoặc payload, trừ kết nối an toàn | Chỉ tham chiếu kho khóa | Redaction | [SECRET] | Không ghi log |
| context-dependent | Quét và loại bỏ định danh nhúng | Loại bỏ dữ liệu cá nhân trước khi đưa vào xử lý | Token hóa định danh có tiền tố trong văn bản tự do | TOK-TXN-8B21D4E0 | Lưu mã băm tài liệu và số lần loại bỏ |

Hệ thống hiện thực đúng tinh thần của cột quy định về che và token hóa thông qua ánh
xạ theo lớp phân loại: redaction cho lớp confidential và restricted-secret, token hóa
tất định cho lớp restricted. Cách che được suy ra từ mức phân loại của trường.

## 5.7. Phạm vi áp dụng và định hướng hoàn thiện

Phạm vi hiện tại của cơ chế che dữ liệu bao gồm việc che tại điểm kết xuất của Risk
Agent với hai kỹ thuật redaction và token hóa tất định, bám sát sáu lớp phân loại của
20_DATA_CLASS và có bằng chứng che dữ liệu kèm nguồn chính sách.

Bên cạnh đó, nhóm phát triển xác định rõ các ranh giới áp dụng hiện tại và định hướng
hoàn thiện tương ứng, nhằm thể hiện năng lực làm chủ giải pháp thay vì tuyên bố vượt
quá thực tế:

Về nhật ký vận hành, cơ chế che hiện được áp dụng ở bản tin bàn giao của Risk Agent,
trong khi nhật ký của bước Finance còn lưu một số giá trị tài chính ở dạng gốc. Định
hướng hoàn thiện là áp dụng chính thành phần Masker trong quá trình ghi nhật ký để che
các trường thuộc lớp confidential trước khi lưu, bảo đảm nhất quán tuyệt đối với quy
định ghi log của chính sách.

Về ranh giới với dịch vụ ngoại vi, hệ thống bảo vệ dữ liệu bằng cơ chế tối thiểu hóa
trường dữ liệu và phê duyệt của con người trước khi gọi, thay vì che giá trị. Đây là
lựa chọn thiết kế có chủ đích và được trình bày chi tiết tại Mục 6.

Về phân loại mặc định, một trường không nằm trong chính sách lẫn ánh xạ bổ sung hiện
được xếp mặc định vào lớp internal. Định hướng hoàn thiện là chuyển mặc định sang lớp
confidential theo nguyên tắc an toàn trước, nhằm bảo vệ tốt hơn với các trường mới
hoặc chưa xác định.

Về dữ liệu văn bản tự do, lớp context-dependent hiện tập trung token hóa các định danh
có tiền tố. Khi hệ thống được mở rộng để xử lý tài liệu tự do, sẽ bổ sung bước quét và
loại bỏ dữ liệu cá nhân tổng quát.

Về các kỹ thuật chưa áp dụng, hệ thống lựa chọn redaction toàn phần thay cho partial
masking để bảo đảm an toàn cao hơn, và giữ nguyên độ chính xác dữ liệu cho các tác
nhân nội bộ thay vì generalization. Partial masking có thể được bổ sung cho mục đích
hiển thị thân thiện với người dùng mà không ảnh hưởng đến dữ liệu bàn giao.

Tổng kết, cơ chế che dữ liệu của hệ thống được xây dựng theo hướng điều khiển bằng
chính sách, có tính tất định và có bằng chứng kiểm toán, bám sát bảng phân loại
20_DATA_CLASS. Các giới hạn đều đã được nhận diện và có phương án khắc phục khả thi.
