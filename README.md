# Serverless Order Processing with AWS Step Functions

SE 4458 – Software for Large Scale Systems

**Demonstration video:** [Watch on Google Drive](https://drive.google.com/file/d/1Ng-DMuLlG_LBVAFsX2sX_iNX4GG612HL/view)

## 1. Overview

A customer order is uploaded to S3 as a JSON file. EventBridge starts a Step Functions workflow that validates the order, checks the customer and the products, reserves stock, charges the customer, confirms or rejects the order and notifies the customer. A second, scheduled workflow writes a summary of the processed orders to S3.

| Path | Content |
|---|---|
| `template.yaml` | All AWS resources: tables, buckets, functions, **EventBridge rule** (`NewOrderRule`), **Scheduler** (`ReportSchedule`), IAM roles, logs, alarms |
| `functions/` | 13 Lambda functions, one folder each |
| `layers/common/python/` | Shared error classes, DynamoDB helpers, logging |
| `statemachines/` | Both workflows in Amazon States Language (JSON) |
| `seed/` | Sample customers and products, and the loading script |
| `orders/` | Order files for the test scenarios |
| `tests/` | Automated tests that run without an AWS account |
| `demo/` | Script that sends the demonstration orders and prints the results |
| `docs/` | Architecture and workflow diagrams |

## 2. Architecture

![System architecture](docs/architecture.png)

1. **Order path:** `orders/*.json` uploaded to the incoming bucket → S3 "Object Created" event → EventBridge rule → order processing workflow → Lambda functions → DynamoDB.
2. **Report path:** EventBridge Scheduler → reporting workflow → query on DynamoDB → JSON file in the reports bucket.
3. **Monitoring:** both workflows write their execution history to CloudWatch Logs, the functions log one JSON line per event with the `orderId`, and an alarm goes off when an execution fails.

The rule matches only the incoming bucket and only `orders/*.json`. Reports go to a second bucket that sends no events, so a report can never start a workflow.

## 3. Workflows

### Order processing

![Order processing workflow](docs/workflow.png)

| Step | State | Type | Result |
|---|---|---|---|
| 1 | `ValidateOrder` | Task | Reads the file, checks it, merges repeated products |
| 2 | `RegisterOrder`, `IsDuplicate` | Task, Choice | Claims the `orderId`; a second submission stops here |
| 3 | `IsValid` | Choice | Invalid orders are rejected |
| 4 | `RunChecks` | Parallel | `CheckCustomer` next to a **Map** that runs `CheckProduct` per line |
| 5 | `CanBeProcessed` | Choice | Blocked customer or missing stock is rejected |
| 6 | `CalculateTotal` | Task | Discount, delivery, and prices frozen in the order |
| 7 | `ReserveInventory` | Task | Deducts all lines in one transaction |
| 8 | `ProcessPayment` | Task | Charges once; temporary failures are retried |
| 9 | `ConfirmOrder` | Task | Final status `CONFIRMED` |
| 10 | `SendNotification` | Task | Failure is recorded and nothing else is repeated |

How each error is handled:

| Error | Retry | Then |
|---|---|---|
| `InventoryConflictError` | 5 times, increasing wait with jitter | technical failure |
| `InsufficientStockError` | no | reject |
| `TemporaryPaymentError` | 3 times (2 s, 4 s, 8 s) | return stock, reject |
| `PermanentPaymentError` | no | return stock, reject |
| Any other error | 2 times | refund, return stock, reject, execution **fails** |
| Lambda throttling | 6 times | as above |

If `ValidateOrder` or `RegisterOrder` still fails after its retries, the execution fails directly: nothing has been reserved or paid yet.

End states: `OrderConfirmed`, `OrderRejected` and `DuplicateIgnored` succeed. `WorkflowFailed` and `ManualReviewRequired` fail.

### Reporting

`SummarizeOrders` queries the orders of the reporting window and returns only totals. `SaveReport` writes them to `reports/YYYY/MM/DD/summary-<time>.json`.

## 4. Database design

DynamoDB, four tables, on-demand capacity. Money is stored as whole cents, time as UTC.

| Table | Key | Main attributes |
|---|---|---|
| Customers | `customerId` | `name`, `eligibilityStatus` |
| Products | `productId` | `name`, `unitPriceCents`, `availableQuantity` |
| Orders | `orderId` | `customerId`, `status`, `items`, `totalCents`, `createdAt`, `processedAt`, `rejectionCode`, `inventoryReserved`, `executionId`, `notificationStatus` |
| Payments | `orderId` | `paymentId`, `amountCents`, `status` (`PAID` or `REFUNDED`) |

- **Order items** are a list inside the order: `productId`, `name`, `quantity`, `unitPriceCents` at the time of purchase. They are always read and written together with the order.
- **Report index** `processedDate-processedAt-index` on Orders lets the report query a time range instead of scanning the table. The two keys are written only with a final status, so unfinished orders are not in the index.

## 5. Business assumptions and design decisions

**1. What is a valid order?**
- *Ambiguity:* the assignment does not define it.
- *Decision:* `orderId`, `customerId` and `productId` have 1–64 letters, digits, `-` or `_`; 1–50 lines; whole quantities from 1 to 1000; payment method `CREDIT_CARD`, `DEBIT_CARD` or `BANK_TRANSFER`; delivery `STANDARD` or `EXPRESS`.
- *Reason:* bad data should stop before it reaches stock or payment. The line limit also keeps the stock transaction under DynamoDB's limit of 100 items.
- *Implementation:* `validate_order`.
- *Limitation:* larger orders must be split.

**2. Are invalid orders stored?**
- *Ambiguity:* a broken file may have no `orderId`.
- *Decision:* yes, as `REJECTED`, and they count in the report. Without a usable ID they get `INVALID-<hash of bucket, key and ETag>`.
- *Reason:* every submission leaves a trace. A hash gives the same ID when EventBridge delivers the same event twice; a timestamp would not.
- *Implementation:* `validate_order`, `register_order`.
- *Limitation:* the same broken file uploaded again under the same name is recorded once.

**3. How are duplicates identified?**
- *Ambiguity:* the same order can arrive again, in the same or another file.
- *Decision:* by `orderId` only. The first submission wins, whatever its result.
- *Reason:* a conditional write is safe even when two copies arrive together.
- *Implementation:* `register_order` stores the `executionId`, so a Step Functions retry is not mistaken for a duplicate.
- *Limitation:* a rejected order needs a new `orderId`. Duplicates are logged but not counted in the report.

**4. Repeated products in one order**
- *Ambiguity:* two lines may name the same product.
- *Decision:* their quantities are added.
- *Reason:* a DynamoDB transaction may touch an item only once, and the stock check must see the full quantity.
- *Implementation:* `merge_items` in `validate_order`.
- *Limitation:* the stored order shows one line, not the original two.

**5. Discount and delivery**
- *Ambiguity:* does the $500 limit include delivery?
- *Decision:* 10% off when the product subtotal is **above** $500; exactly $500 gets none. The $15 is added afterwards and is not discounted.
- *Reason:* the discount rewards the products bought, not the shipping method.
- *Implementation:* `calculate_total`.
- *Limitation:* one currency (USD), no tax.

**6. When is inventory updated?**
- *Ambiguity:* before or after payment?
- *Decision:* deducted just before payment, returned if the order is not completed.
- *Reason:* nobody is charged for a product that is already gone.
- *Implementation:* `reserve_inventory`, `compensate_order`.
- *Limitation:* during payment retries the stock is held, so another customer may be rejected although the first order fails later.

**7. Temporary and permanent payment failures**
- *Ambiguity:* the payment is simulated.
- *Decision:* the optional field `simulatePayment` selects `TEMP_FAIL` (fails twice, then works), `TEMP_FAIL_ALWAYS` or `PERMANENT_FAIL`. Each kind raises its own error class.
- *Reason:* Step Functions can then retry only what can recover. The attempt number comes from `$$.State.RetryCount`, so the function keeps no state.
- *Implementation:* `process_payment` and the `Retry`/`Catch` blocks of that state.
- *Limitation:* a real provider's error codes would have to be mapped to these two classes.

**8. Payment succeeds but a later step fails**
- *Ambiguity:* the money is taken but the order is not confirmed.
- *Decision:* refund, return the stock, reject the order, end the execution as failed.
- *Reason:* the customer must not pay for an unconfirmed order.
- *Implementation:* `compensate_order`; demonstrated with `simulateConfirm: "FAIL"`.
- *Limitation:* if compensation itself keeps failing, the workflow stops in `ManualReviewRequired`.

**9. Notification failure**
- *Ambiguity:* does it affect the order?
- *Decision:* no. After its retries, `notificationStatus` becomes `FAILED` and the order keeps its status.
- *Reason:* a message is less important than a completed sale.
- *Implementation:* `Catch` of `SendNotification`; demonstrated with `simulateNotification: "FAIL"`.
- *Limitation:* the message is not sent later. Customers of rejected orders are notified too.

**10. Reporting period**
- *Ambiguity:* not defined.
- *Decision:* the 24 hours before the scheduled time; in production every day at 23:00, Europe/Istanbul. For the demonstration it runs every 5 minutes with the same window.
- *Reason:* "since midnight" would never report orders from 23:00 to 24:00.
- *Implementation:* `ReportSchedule`, `summarize_orders`.
- *Limitation:* demonstration reports overlap. The index is updated a moment after the table, so an order finished just before the run may be missing.

**11. No orders in the period**
- *Ambiguity:* skip the report or not?
- *Decision:* a normal report with zeros.
- *Reason:* a missing file would look like a broken schedule.
- *Implementation:* `summarize_orders`.
- *Limitation:* none.

**12. Several executions use the same product**
- *Ambiguity:* two orders can pass the first stock check together.
- *Decision:* the first check is only an early exit. The binding check is the condition `availableQuantity >= quantity` in the reservation transaction.
- *Reason:* DynamoDB checks and deducts in one step, so stock cannot become negative.
- *Implementation:* `reserve_inventory` separates "sold out" (reject) from "conflict" (retry).
- *Limitation:* many orders for one product cause conflicts and retries.

**13. Rejection is not a failed execution**
- *Ambiguity:* should a rejected order be red in the console?
- *Decision:* business rejections end in `Succeed`, technical errors in `Fail`.
- *Reason:* alarms then show only real problems.
- *Implementation:* `OrderResult` state.
- *Limitation:* rejected orders must be looked up in the table or the report.

**14. Unknown customer or product**
- *Ambiguity:* the assignment covers blocked customers and insufficient stock, but not IDs that do not exist in the database.
- *Decision:* the order is rejected, with `UNKNOWN_CUSTOMER` for a customer and `PRODUCT_UNAVAILABLE` for a product. If one product is unavailable, the whole order is rejected.
- *Reason:* eligibility, price and stock can only come from the database, so such an order cannot be checked or priced.
- *Implementation:* `check_customer`, `check_product` and the `CanBeProcessed` state.
- *Limitation:* there is no partial delivery of the available products.

## 6. Deployment

Requirements: an AWS account, AWS CLI, AWS SAM CLI, Python 3.10 or newer.

```
aws configure
pip install -r requirements-dev.txt
python -m pytest
sam deploy --guided --stack-name order-processing --capabilities CAPABILITY_IAM
python seed/load_seed.py --stack order-processing
```

On Windows, use `py -m venv .venv` and then `.\.venv\Scripts\python.exe` in place of `python`.

**Region:** this project was deployed to Europe (Stockholm), `eu-north-1`. Accounts created with the new AWS sign-up are assigned one Region and cannot deploy to others; the assigned Region is shown in AWS Settings under Project.

`sam build` is not needed: the functions use only the AWS SDK that Lambda already includes. Accept the defaults of `sam deploy --guided`; the outputs show the bucket names.

Submit an order (use the `IncomingOrdersBucketName` output):

```
aws s3 cp orders/T01-valid.json s3://BUCKET/orders/T01-valid.json
```

**Turn on the schedule for the demonstration:** run `sam deploy --guided` again and enter `rate(5 minutes)` for `ReportScheduleExpression` and `ENABLED` for `ReportScheduleState`.

**Clean up after the video:** empty both buckets, then run `sam delete --stack-name order-processing`. Lambda log groups (`/aws/lambda/order-processing-...`) stay and can be deleted in CloudWatch.

## 7. Test scenarios

`python -m pytest` runs T1–T10, the reporting workflow and the extra cases locally. It executes the real ASL files in a simulator (moto) with fake AWS services. The S3 event, the schedule and the IAM permissions can only be tested on AWS.

The actual results below were recorded on AWS on 26 December 2026, in `eu-north-1`.

Load the seed data once, then upload the files in this order. An `orderId` works only once; to repeat a test, change the ID.

| Test | Input | Expected result | Actual result on AWS |
|---|---|---|---|
| T1 | `T01-valid.json` | `CONFIRMED`, total $235.00 | `CONFIRMED`, $235.00; P100 100 → 98, P200 50 → 49 |
| T2 | `T02a`, `T02b`, `T02c` | `REJECTED`, `INVALID_ORDER` | `ORD-1002` and two `INVALID-<hash>` records, all `REJECTED` with `INVALID_ORDER` |
| T3 | `T03-insufficient-stock.json` | `REJECTED`, `PRODUCT_UNAVAILABLE` | `ORD-1003` `REJECTED`, `PRODUCT_UNAVAILABLE` |
| T4 | `T04-blocked-customer.json` | `REJECTED`, `CUSTOMER_BLOCKED` | `ORD-1004` `REJECTED`, `CUSTOMER_BLOCKED` |
| T5 | `T05-multiple-products.json` | 3 products, P100 merged to 3 units, total $513.00 | `ORD-1005` `CONFIRMED`, $513.00; stock of all three products reduced |
| T6 | `T06-temporary-payment-failure.json` | Two failed attempts, then `CONFIRMED` | `TemporaryPaymentError` at `retryCount` 0 and 1, paid at 2; `ORD-1006` `CONFIRMED` |
| T7 | `T07-permanent-payment-failure.json` | `REJECTED`, `PAYMENT_DECLINED`, P200 stock unchanged | `ORD-1007` `REJECTED`, `PAYMENT_DECLINED` after one attempt; no payment record, P200 stays 48 |
| T8 | `T08-duplicate.json` (after T1) | `DuplicateIgnored`, one payment, stock unchanged | 12 executions but 11 orders; one payment for `ORD-1001`, stock not deducted again |
| T9 | `T09-inventory-update.json` | P300 stock 20 → 17 | `ORD-1009` `CONFIRMED`, $1365.00; P300 20 → 17 |
| T10 | `T10-price-change.json`, then change the price of P400 in the DynamoDB console | Order stays $540.00 with unit price $300.00 | P400 raised to $999.00; `ORD-1010` still $540.00 with unit price $300.00 |
| T11 | Schedule enabled | New report in the reports bucket every 5 minutes | Three reports, 5 minutes apart, without manual start: 11 processed, 5 successful, 6 rejected, revenue $2703.00 |
| X1 | `X1-payment-retries-exhausted.json` | 4 attempts, `REJECTED`, stock returned | `ORD-2001` `REJECTED`, `PAYMENT_UNAVAILABLE`; no payment record, stock returned |
| X2 | `X2-notification-failure.json` | `CONFIRMED`, notification `FAILED`, one payment | `ORD-2002` `CONFIRMED`, notification `FAILED`, one payment |
| X3 | `X3-failure-after-payment.json` | Payment `REFUNDED`, stock returned, execution failed | Execution `FAILED`; `ORD-2003` `REJECTED`, payment `REFUNDED`, P100 back to 93 |
| X4 | `X4a` and `X4b` together | One `CONFIRMED`, one `REJECTED`, P500 stock 0 | Started 30 ms apart: `ORD-2004B` `CONFIRMED`, `ORD-2004A` `REJECTED`; P500 stock 0, one payment |

## 8. Architecture and scalability questions

**1. Why Standard Workflows?**
An order here involves a payment, so reliability matters more than price. Standard Workflows run each execution exactly once, while asynchronous Express Workflows may run one more than once. Standard also keeps the full history in the console, which shows which state failed and how it was retried. An execution takes seconds, so the 5-minute limit of Express would not be a problem, and Express would be cheaper: a two-item order uses about 20 state transitions, so 100,000 orders are about 2 million transitions, or roughly $50 at $0.000025 each. For a sustained high volume, Express would be worth considering, because the conditional writes already make the steps safe to repeat. The reporting workflow runs once a day in production, so its cost does not matter.

**2. Why DynamoDB?**
Almost every access is by a known key: one customer, one product, one order. The two hard rules, no duplicate orders and no negative stock, are single conditional writes. Each Lambda invocation uses HTTP requests, so there is no connection pool to exhaust; with RDS, many concurrent invocations would need RDS Proxy. On-demand capacity grows with the traffic. The limits are single hot items: many orders for one product compete for one record, and all orders of a day share one partition of the report index (100,000 per hour is about 28 writes per second, far below the 1,000 per second of a partition).

**3. What runs in parallel?**
`CheckCustomer` and the product checks run in parallel because they only read and do not need each other's result. The Map state also checks the order lines in parallel, up to 10 at a time. The rest is sequential because each step needs the one before: registration must come before everything to stop duplicates, the total needs the prices from the checks, payment needs the total and the reserved stock, confirmation needs the payment, and the notification needs the final result.

**4. What if 100,000 files arrive in one hour?**
Spread evenly, that is about 28 orders, 560 state transitions and 280 Lambda invocations per second. Possible bottlenecks:
- **State transitions:** the default quota is 800 per second in Stockholm, where this project runs (5,000 in the largest regions), so a burst can be throttled.
- **Lambda concurrency:** 1,000 by default, but much lower in new accounts. The workflow retries throttled calls six times; after that the order would be rejected as a technical failure.
- **Popular products:** transactions on the same product conflict and are retried.

With SQS between EventBridge and the workflow, the queue would absorb the burst. A consumer with limited concurrency would start executions at a rate that the quotas allow, waiting orders would stay in the queue instead of failing, and a dead-letter queue would keep the ones that could not be started. The `orderId` check already handles messages that SQS delivers twice.

**5. Two customers want the last unit, or a step fails after payment?**
Both orders may pass `CheckProduct`, but `ReserveInventory` deducts only if enough stock is left at that moment. One transaction succeeds; the other gets `InsufficientStockError` and is rejected before any payment (test X4). If a step fails after payment, `CompensateOrder` sets the payment to `REFUNDED` and returns the stock in a transaction with the `inventoryReserved` flag, so repeating it has no second effect (test X3). This is the saga pattern: there is no transaction over all steps, but each step has an action that undoes it.

Sources for quotas and prices: [Step Functions quotas](https://docs.aws.amazon.com/step-functions/latest/dg/service-quotas.html), [Step Functions pricing](https://aws.amazon.com/step-functions/pricing), [Lambda quotas](https://docs.aws.amazon.com/lambda/latest/dg/gettingstarted-limits.html).

## 9. Known limitations

- Payment and notification are simulated.
- If `RegisterOrder` writes the record but all of its attempts lose their response, the order stays `PENDING` and must be corrected by hand.
- There is no queue in front of the workflow (see question 4).
- The alarms have no recipient; they are only visible in CloudWatch.
- `simulatePayment`, `simulateConfirm` and `simulateNotification` are for demonstration and would be removed in production.
