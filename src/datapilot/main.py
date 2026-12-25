from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from datapilot.config import get_settings
from datapilot.engine import execute
from datapilot.planner import rule_plan
from datapilot.workspace import router
from datapilot.quality_api import router as quality_router
from datapilot.audit_api import router as audit_router

settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version="1.3.0",
)
app.include_router(router)
app.include_router(quality_router)
app.include_router(audit_router)


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=500)


@app.post("/analyze")
def analyze(body: Question):
    today = datetime.now(timezone(timedelta(hours=8))).date()
    return execute(rule_plan(body.question, today))


app.mount("/", StaticFiles(directory=Path(__file__).with_name("web"), html=True), name="dashboard")
