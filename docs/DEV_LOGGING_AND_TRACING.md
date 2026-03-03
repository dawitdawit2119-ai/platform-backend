## Backend Logging & Tracing Guide (Dev Environment)

### 1. Purpose

This document explains **how to find, filter, and follow backend logs end‑to‑end** for the dev environment, using:

- **AWS CloudWatch Logs Insights**
- **Structured JSON logs** from the backend (`rest-backend-dev`)
- The **`correlation_id`** field added to each HTTP request log

Goal: make it easy to see the **full, uninterrupted story for a single request**, even when many Lambdas are running in parallel.

---

### 2. Where logs live

- **REST backend (FastAPI on Lambda)**
  - Lambda function: `rest-backend-dev`
  - Log group: **`/aws/lambda/rest-backend-dev`**

- **Job handler (SQS Lambda)**
  - Lambda function: `job-handler-dev`
  - Log group: **`/aws/lambda/job-handler-dev`**

This guide focuses on **API request tracing** in `rest-backend-dev`.

---

### 3. Log format & correlation IDs

The backend uses **`aws_lambda_powertools.Logger`** (`src/core/app_logging.py`) to emit **structured JSON logs**.

For every incoming HTTP request, the middleware `RequestLoggingMiddleware` (`src/middlewares/request_logging.py`) writes a log entry like:

```json
{
  "level": "INFO",
  "message": "HTTP request",
  "service": "backend-DEV",
  "method": "GET",
  "path": "/api/v1/auth/captcha",
  "client_ip": "1.2.3.4",
  "status_code": 200,
  "duration_ms": 35.42,
  "correlation_id": "Root=1-699d5de5-33fc59224f0cccd56fb888cf",
  "xray_trace_id": "1-699d5de5-33fc59224f0cccd56fb888cf"
}
```

**`correlation_id` rules:**

- Taken from the first non‑empty of:
  - `X-Request-Id` header, or
  - `X-Correlation-Id` header, or
  - `x-amzn-trace-id` header (from ALB / CloudFront)
- If none are present, a **new UUID** is generated.

This means:

- Every request gets **some** `correlation_id`.
- If clients/frontends pass their own `X-Request-Id`, you can trace a call from browser → backend using the same ID.

---

### 4. Basic workflow: follow one request end‑to‑end

#### 4.1 Open Logs Insights for the backend

1. Go to **AWS Console → CloudWatch**.
2. Left menu → **Logs → Logs Insights**.
3. In the log group dropdown, select:
   - **`/aws/lambda/rest-backend-dev`**
4. Choose a time range (e.g. **Last 1 hour**).

#### 4.2 Find the request of interest and copy its `correlation_id`

Run this query:

```sql
fields @timestamp, level, message, method, path, status_code, duration_ms, correlation_id
| filter message = "HTTP request"
| sort @timestamp desc
| limit 50
```

- Hit **Run query**.
- In the results:
  - Find the row for the request you care about (by `path`, `status_code`, or time).
  - **Copy the `correlation_id`** from that row.

#### 4.3 Replay the full, uninterrupted log for that request

Paste the `correlation_id` into this query:

```sql
fields @timestamp, level, message, method, path, status_code, duration_ms, correlation_id, @log
| filter correlation_id = 'PASTE_CORRELATION_ID_HERE'
| sort @timestamp asc
```

- Replace `'PASTE_CORRELATION_ID_HERE'` with the actual value.
- Run the query.

You now see a **chronological, uninterrupted sequence** of log lines for that single request, even if dozens of requests were handled in parallel at the same time.

---

### 5. Useful pre‑built queries (cheat sheet)

You can **save** these queries in CloudWatch Logs Insights for quick access.

#### 5.1 Recent errors

```sql
fields @timestamp, level, message, method, path, status_code, duration_ms, correlation_id
| filter level = "ERROR" or status_code >= 500
| sort @timestamp desc
| limit 100
```

From any row, grab `correlation_id`, then use the query in **4.3** to see the full story.

#### 5.2 Slow requests (> 1 second)

```sql
fields @timestamp, message, method, path, status_code, duration_ms, correlation_id
| filter message = "HTTP request" and duration_ms > 1000
| sort duration_ms desc
| limit 100
```

Focus on outliers; again, copy `correlation_id` and drill down with the query in **4.3**.

#### 5.3 Filter by path (e.g. payment flows)

```sql
fields @timestamp, message, method, path, status_code, duration_ms, correlation_id
| filter message = "HTTP request"
  and path like '/pay%'
| sort @timestamp desc
| limit 100
```

#### 5.4 Filter by status code (e.g. all 401s / 403s)

```sql
fields @timestamp, message, method, path, status_code, duration_ms, correlation_id
| filter message = "HTTP request"
  and status_code = 401
| sort @timestamp desc
| limit 100
```

---

### 6. Recommended debugging workflow

**When investigating a bug / incident:**

1. **Start broad**
   - Use one of the pre‑built queries (errors, slow requests, or by path).
2. **Pick a single example**
   - Choose one failing or slow request from the results.
   - Copy its `correlation_id`.
3. **Drill into that request**
   - Run the filtered query from **4.3**.
   - Read the timeline top‑to‑bottom:
     - Request came in
     - Any debug logs you wrote
     - Any warnings/errors/exceptions
4. **Iterate**
   - Repeat with a few more `correlation_id`s if needed to see patterns.

This approach avoids scrolling through raw, interleaved logs and gives you a **clean narrative** per request.

---

### 7. Developer best practices for logging

To keep logs useful and traceable:

- **Use the shared logger**
  - Prefer `src.core.app_logging.logger` (Powertools logger) instead of `print`.
  - Example:

    ```python
    from src.core.app_logging import logger

    logger.info("User login attempt", extra={"user_id": user.id})
    ```

- **Keep log messages single‑line**
  - Avoid multi‑line `print`/tracebacks; structured logs are easier to search.
- **Log context that matters**
  - Good: `user_id`, `order_id`, `payment_id`, key flags, and decision points.
  - Avoid: huge payload dumps (unless temporarily needed for debugging).

If you need to correlate your internal logs more tightly to the HTTP request, you can:

- Use the timestamp proximity to the `"HTTP request"` log for that `correlation_id`.
- Or (in future enhancements) we can extend the logger usage to automatically attach `correlation_id` to more log lines via context.

---

### 8. Summary

- Every HTTP request to `rest-backend-dev` now has a **`correlation_id`** in logs.
- Use **CloudWatch Logs Insights** (not raw log streams) to:
  - Find a request by path/status/time
  - Copy its `correlation_id`
  - Filter by that ID to see the **entire, uninterrupted log story** for that request.

