# Competitive Intelligence Report API

Generate CI reports on-demand via API. Designed for Clay integration.

## API Specification

### Endpoint

```
POST /api/generate-report
```

### Request

```json
{
  "company_name": "Brisk Teaching",
  "company_url": "https://www.briskteaching.com",
  "competitors": ["magicschool.ai", "eduaide.ai"],  // optional - auto-discovered if not provided
  "include_ads": true,                               // optional - scrape ad libraries
  "webhook_url": "https://your-webhook.com/callback" // optional - for async delivery
}
```

### Response (Sync - for small reports)

```json
{
  "status": "success",
  "report_url": "https://your-bucket.s3.amazonaws.com/reports/brisk-teaching-2026-02-10.pdf",
  "report_data": {
    "company_name": "Brisk Teaching",
    "positioning": "Personalize instruction with AI, right in your workflow",
    "funding": "$21.9M",
    "competitors_analyzed": 5,
    "ad_counts": {
      "linkedin": 10,
      "google": 25,
      "meta": 0
    }
  },
  "generated_at": "2026-02-10T17:54:00Z"
}
```

### Response (Async - for full reports with ad scraping)

```json
{
  "status": "processing",
  "job_id": "ci-report-abc123",
  "estimated_time_seconds": 120,
  "poll_url": "/api/report-status/ci-report-abc123"
}
```

### Status Check Endpoint

```
GET /api/report-status/{job_id}
```

```json
{
  "status": "completed",  // "processing" | "completed" | "failed"
  "report_url": "https://...",
  "report_data": { ... }
}
```

---

## Clay Integration

### Step 1: Add HTTP Request Column

| Setting | Value |
|---------|-------|
| Method | POST |
| URL | `https://your-api.railway.app/api/generate-report` |
| Headers | `{"Authorization": "Bearer YOUR_API_KEY", "Content-Type": "application/json"}` |
| Body | See below |

### Step 2: Configure Request Body

```json
{
  "company_name": "{{Company Name}}",
  "company_url": "{{Website}}",
  "include_ads": false
}
```

For faster Clay runs, set `include_ads: false` (ad scraping adds ~60-90 seconds).

### Step 3: Extract PDF URL

Add a formula column to extract the PDF URL from the response:

```
{{HTTP Request.report_url}}
```

### Step 4: Use in Email Sequence

```
Hi {{First Name}},

I put together a competitive analysis of {{Company Name}} vs. the AI teaching tool market.

Here's what stood out:
- {{HTTP Request.report_data.positioning}}
- {{HTTP Request.report_data.competitors_analyzed}} competitors analyzed

Full report: {{HTTP Request.report_url}}

Worth a quick look?
```

---

## Rate Limits

| Tier | Requests/min | Concurrent | Ad Scraping |
|------|-------------|------------|-------------|
| Free | 5 | 1 | No |
| Pro | 30 | 5 | Yes |
| Enterprise | Unlimited | 20 | Yes |

---

## Deployment Options

### Railway (Recommended)
```bash
railway login
railway init
railway up
```

### Docker
```bash
docker build -t ci-report-api .
docker run -p 8000:8000 ci-report-api
```

### Environment Variables

```
ANTHROPIC_API_KEY=sk-ant-...
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
S3_BUCKET=your-ci-reports-bucket
API_KEY=your-secret-api-key
PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
```
