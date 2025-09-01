# api.py
import re
from typing import Any, Dict, Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# Chatbot imports
from Main import (
    answer_with_rag,
    classify_intent,
    calc_income_tax_24_25,
    dedupe,
    load_profile,
)

# ---- Static files (serve the website) ----
from pathlib import Path
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, Response

STATIC_DIR = Path(__file__).parent / "web"

app = FastAPI(title="RITA — UK Tax Assistant")

# CORS: since UI is same-origin, you can tighten or even remove this in prod
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],          # change to your domain(s) in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount static assets and homepage
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def homepage():
        return FileResponse(STATIC_DIR / "index.html")

    # Optional: suppress favicon 404s if you don't ship one
    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        ico = STATIC_DIR / "favicon.ico"
        return FileResponse(ico) if ico.exists() else Response(status_code=204)

# ---- API types ----
DEFAULT_PROFILE = load_profile()

class ChatIn(BaseModel):
    message: str
    profile: Optional[Dict[str, Any]] = None  # optional override from UI

class ChatOut(BaseModel):
    reply: str

# ---- Health ----
@app.get("/health")
def health():
    return {"ok": True}

# ---- Chat endpoint ----
@app.post("/chat", response_model=ChatOut)
def chat(body: ChatIn):
    q = (body.message or "").strip()
    profile = body.profile or DEFAULT_PROFILE

    # Intent routing
    intent = classify_intent(q).get("intent", "tax_question")
    if intent == "calculate":
        m = re.search(r"([\£]?\s*\d[\d,\.]*)", q)
        income = float(m.group(1).replace("£", "").replace(",", "")) if m else 0.0
        calc = calc_income_tax_24_25(income)
        text = (
            f"Direct answer: income tax on £{income:,.2f} for {profile.get('region','England/Wales')} "
            f"in 2024/25 is ~£{calc['tax_due']:,.2f} (effective {calc['effective_rate']:.1f}%).\n"
            f"- Assumes standard Personal Allowance (£12,570) and no adjustments\n"
            f"- Excludes National Insurance, student loans, benefits-in-kind\n"
            f"- Rates: 20% basic, 40% higher, 45% additional (England/Wales)\n"
            f"This is general information, not personal tax advice.\n"
            f"Source: https://www.gov.uk/income-tax-rates"
        )
        return {"reply": text}

    # Default: RAG with profile awareness
    out = answer_with_rag(q, profile)
    reply = out.get("text", "").strip()

    # Append sources for the UI to render
    if out.get("sources"):
        srcs = dedupe(out["sources"])
        reply += "\nSources:\n" + "\n".join(f" • {u}" for u in srcs)

    return {"reply": reply}
