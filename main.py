"""
Competitive Intelligence Report API
Generates CI reports on-demand for Clay integration.
"""

import os
import json
import asyncio
from datetime import datetime
from typing import Optional
from uuid import uuid4

from fastapi import FastAPI, HTTPException, BackgroundTasks, Depends, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, HttpUrl
import anthropic
import boto3
from playwright.async_api import async_playwright

# ============================================================================
# Configuration
# ============================================================================

app = FastAPI(
    title="CI Report API",
    description="Generate competitive intelligence reports on-demand",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory job store (use Redis in production)
jobs = {}

# ============================================================================
# Models
# ============================================================================

class ReportRequest(BaseModel):
    company_name: str
    company_url: HttpUrl
    competitors: Optional[list[str]] = None  # Auto-discover if not provided
    include_ads: bool = False  # Ad scraping adds time
    webhook_url: Optional[HttpUrl] = None  # For async callback

class ReportResponse(BaseModel):
    status: str
    report_url: Optional[str] = None
    report_data: Optional[dict] = None
    job_id: Optional[str] = None
    estimated_time_seconds: Optional[int] = None
    poll_url: Optional[str] = None
    generated_at: Optional[str] = None

class JobStatus(BaseModel):
    status: str  # processing, completed, failed
    report_url: Optional[str] = None
    report_data: Optional[dict] = None
    error: Optional[str] = None

# ============================================================================
# Auth
# ============================================================================

async def verify_api_key(authorization: str = Header(...)):
    """Simple API key auth. Use proper auth in production."""
    expected_key = os.getenv("API_KEY", "dev-key-change-me")
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Invalid authorization header")
    token = authorization.replace("Bearer ", "")
    if token != expected_key:
        raise HTTPException(status_code=401, detail="Invalid API key")
    return token

# ============================================================================
# Core Report Generation
# ============================================================================

async def analyze_website(url: str) -> dict:
    """Fetch and analyze a company website using Claude."""
    client = anthropic.Anthropic()

    # Fetch website content
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()
        await page.goto(str(url), wait_until="networkidle", timeout=30000)
        content = await page.content()
        title = await page.title()
        await browser.close()

    # Analyze with Claude
    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=2000,
        messages=[{
            "role": "user",
            "content": f"""Analyze this company website and extract:
1. Primary positioning/headline
2. Key value propositions (3-5 bullets)
3. Target audience
4. Pricing model (if visible)
5. Key features/differentiators

Website title: {title}
Website content (first 10000 chars):
{content[:10000]}

Return as JSON:
{{
  "positioning": "...",
  "value_props": ["...", "..."],
  "target_audience": "...",
  "pricing": "...",
  "features": ["...", "..."]
}}"""
        }]
    )

    try:
        return json.loads(response.content[0].text)
    except:
        return {"positioning": "Unable to extract", "value_props": [], "features": []}

async def discover_competitors(company_name: str, industry_context: str) -> list[str]:
    """Use Claude to identify likely competitors."""
    client = anthropic.Anthropic()

    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=500,
        messages=[{
            "role": "user",
            "content": f"""List 3-5 direct competitors for {company_name}.
Context: {industry_context}

Return as JSON array of domain names only:
["competitor1.com", "competitor2.com", ...]"""
        }]
    )

    try:
        return json.loads(response.content[0].text)
    except:
        return []

async def scrape_linkedin_ads(company_slug: str) -> dict:
    """Scrape LinkedIn Ad Library for a company."""
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()

        url = f"https://www.linkedin.com/ad-library/search?accountOwner={company_slug}"
        await page.goto(url, wait_until="networkidle", timeout=30000)

        # Extract ad count from heading
        try:
            heading = await page.query_selector("h1")
            text = await heading.inner_text() if heading else "0 ads"
            ad_count = int(''.join(filter(str.isdigit, text.split()[0]))) if text else 0
        except:
            ad_count = 0

        # Take screenshot
        screenshot_path = f"/tmp/{company_slug}-linkedin-ads.png"
        await page.screenshot(path=screenshot_path, full_page=True)

        await browser.close()

        return {
            "platform": "linkedin",
            "ad_count": ad_count,
            "screenshot_path": screenshot_path
        }

async def scrape_google_ads(domain: str) -> dict:
    """Scrape Google Ads Transparency Center for a domain."""
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()

        url = f"https://adstransparency.google.com/?region=US&domain={domain}"
        await page.goto(url, wait_until="networkidle", timeout=30000)
        await asyncio.sleep(3)  # Wait for ads to load

        # Extract ad count
        try:
            content = await page.content()
            # Look for "X ads" pattern
            import re
            match = re.search(r'(\d+)\s*ads?', content)
            ad_count = int(match.group(1)) if match else 0
        except:
            ad_count = 0

        # Take screenshot
        screenshot_path = f"/tmp/{domain.replace('.', '-')}-google-ads.png"
        await page.screenshot(path=screenshot_path)

        await browser.close()

        return {
            "platform": "google",
            "ad_count": ad_count,
            "screenshot_path": screenshot_path
        }

async def generate_report_pdf(report_data: dict, company_name: str) -> str:
    """Generate PDF report and upload to S3."""
    client = anthropic.Anthropic()

    # Generate HTML report using Claude
    response = client.messages.create(
        model="claude-sonnet-4-20250514",
        max_tokens=8000,
        messages=[{
            "role": "user",
            "content": f"""Generate a professional HTML competitive intelligence report for {company_name}.

Data: {json.dumps(report_data, indent=2)}

Requirements:
- Clean, professional styling (use inline CSS)
- 42 Agency branding (green accent color #5BD675)
- Sections: Executive Summary, Company Analysis, Competitor Analysis, Ad Strategy Comparison, Recommendations
- Tables for comparisons
- Include all data points provided

Return only the HTML, no markdown."""
        }]
    )

    html_content = response.content[0].text

    # Convert to PDF using Playwright
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page()
        await page.set_content(html_content)

        pdf_path = f"/tmp/{company_name.lower().replace(' ', '-')}-ci-report.pdf"
        await page.pdf(path=pdf_path, format="A4", print_background=True)
        await browser.close()

    # Upload to S3
    s3 = boto3.client('s3')
    bucket = os.getenv("S3_BUCKET", "ci-reports")
    key = f"reports/{company_name.lower().replace(' ', '-')}-{datetime.now().strftime('%Y-%m-%d')}.pdf"

    s3.upload_file(pdf_path, bucket, key, ExtraArgs={'ContentType': 'application/pdf', 'ACL': 'public-read'})

    return f"https://{bucket}.s3.amazonaws.com/{key}"

async def generate_full_report(job_id: str, request: ReportRequest):
    """Full report generation pipeline."""
    try:
        jobs[job_id]["status"] = "processing"

        # 1. Analyze target company
        company_data = await analyze_website(str(request.company_url))

        # 2. Discover or use provided competitors
        if request.competitors:
            competitors = request.competitors
        else:
            competitors = await discover_competitors(
                request.company_name,
                company_data.get("positioning", "")
            )

        # 3. Analyze competitors
        competitor_data = []
        for comp in competitors[:5]:  # Limit to 5
            try:
                comp_url = f"https://{comp}" if not comp.startswith("http") else comp
                data = await analyze_website(comp_url)
                data["domain"] = comp
                competitor_data.append(data)
            except Exception as e:
                competitor_data.append({"domain": comp, "error": str(e)})

        # 4. Scrape ads if requested
        ad_data = {"linkedin": 0, "google": 0, "meta": 0}
        if request.include_ads:
            # Target company
            company_slug = request.company_name.lower().replace(" ", "-")
            domain = str(request.company_url).replace("https://", "").replace("http://", "").split("/")[0]

            try:
                linkedin = await scrape_linkedin_ads(company_slug)
                ad_data["linkedin"] = linkedin["ad_count"]
            except:
                pass

            try:
                google = await scrape_google_ads(domain)
                ad_data["google"] = google["ad_count"]
            except:
                pass

        # 5. Compile report data
        report_data = {
            "company_name": request.company_name,
            "company_url": str(request.company_url),
            "company_analysis": company_data,
            "competitors": competitor_data,
            "ad_counts": ad_data,
            "generated_at": datetime.now().isoformat()
        }

        # 6. Generate PDF
        pdf_url = await generate_report_pdf(report_data, request.company_name)

        # 7. Update job status
        jobs[job_id] = {
            "status": "completed",
            "report_url": pdf_url,
            "report_data": {
                "company_name": request.company_name,
                "positioning": company_data.get("positioning"),
                "competitors_analyzed": len(competitor_data),
                "ad_counts": ad_data
            }
        }

        # 8. Send webhook if provided
        if request.webhook_url:
            import httpx
            async with httpx.AsyncClient() as client:
                await client.post(str(request.webhook_url), json=jobs[job_id])

    except Exception as e:
        jobs[job_id] = {
            "status": "failed",
            "error": str(e)
        }

# ============================================================================
# API Routes
# ============================================================================

@app.get("/")
async def root():
    return {"message": "CI Report API", "docs": "/docs"}

@app.post("/api/generate-report", response_model=ReportResponse)
async def generate_report(
    request: ReportRequest,
    background_tasks: BackgroundTasks,
    api_key: str = Depends(verify_api_key)
):
    """
    Generate a competitive intelligence report.

    For Clay integration:
    - Set include_ads=false for faster generation (~30s)
    - Set include_ads=true for full report with ad screenshots (~90s)
    """
    job_id = f"ci-{uuid4().hex[:8]}"
    jobs[job_id] = {"status": "processing"}

    # Run in background
    background_tasks.add_task(generate_full_report, job_id, request)

    estimated_time = 90 if request.include_ads else 30

    return ReportResponse(
        status="processing",
        job_id=job_id,
        estimated_time_seconds=estimated_time,
        poll_url=f"/api/report-status/{job_id}"
    )

@app.get("/api/report-status/{job_id}", response_model=JobStatus)
async def get_report_status(job_id: str, api_key: str = Depends(verify_api_key)):
    """Check the status of a report generation job."""
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    return JobStatus(**jobs[job_id])

@app.post("/api/generate-report-sync", response_model=ReportResponse)
async def generate_report_sync(
    request: ReportRequest,
    api_key: str = Depends(verify_api_key)
):
    """
    Synchronous report generation (blocks until complete).
    Use for testing or when Clay can handle long timeouts.
    """
    job_id = f"ci-{uuid4().hex[:8]}"
    jobs[job_id] = {"status": "processing"}

    await generate_full_report(job_id, request)

    job = jobs[job_id]
    if job["status"] == "failed":
        raise HTTPException(status_code=500, detail=job.get("error", "Unknown error"))

    return ReportResponse(
        status="success",
        report_url=job.get("report_url"),
        report_data=job.get("report_data"),
        generated_at=datetime.now().isoformat()
    )

# ============================================================================
# Health Check
# ============================================================================

@app.get("/health")
async def health():
    return {"status": "healthy", "timestamp": datetime.now().isoformat()}

# ============================================================================
# Run
# ============================================================================

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", 8000)))
