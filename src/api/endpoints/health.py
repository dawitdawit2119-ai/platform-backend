from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session
from src.core.db import get_db

router = APIRouter()


@router.get("/health")
def health_check(db: Session = Depends(get_db)):
    """
    Health check endpoint to verify database connectivity.
    Answers 503 when the database is unreachable, so container health checks and uptime monitors notice.
    """
    try:
        row = db.execute(text("SELECT 1")).fetchone()
        return {"status": "ok", "db": f"connected, result: {row[0]}"}
    except Exception:
        return JSONResponse(status_code=503, content={"status": "error", "db": "unreachable"})
