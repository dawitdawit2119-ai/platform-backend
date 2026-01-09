from datetime import UTC, datetime, timedelta
from fastapi import Depends, HTTPException
from fastapi.responses import StreamingResponse
import io, uuid, random, string

from typing import Tuple

from src.models.models import Captcha
from src.repositories.captcha_repository import CaptchaRepository
from src.repositories.dependencies import get_repository


repo: CaptchaRepository = CaptchaRepository(tenant_enabled=False)

def generate_captcha_text(length=6):
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=length))


def get_captcha()-> Tuple[str, str]:
    """
    Generate a new CAPTCHA image and return it with a unique captcha_id
    """
    captcha_text = generate_captcha_text()
    captcha_id = str(uuid.uuid4())
    
    new_captcha = Captcha(
        captcha_id = captcha_id,
        solution = captcha_text,
        expires_at = datetime.now(UTC) + timedelta(seconds=60)
    )
    repo.create(obj_in=new_captcha.to_dict(include_solution=True))

    return captcha_id, captcha_text

def verify_captcha(captcha_id: str, solution: str):
    """
    Verify the CAPTCHA solution
    """
    captcha = repo.get_captcha_by_id(captcha_id=captcha_id)
    if not captcha:
        raise HTTPException(status_code=400, detail="Invalid CAPTCHA ID")

    if solution.upper() != captcha.solution.upper():
        raise HTTPException(status_code=400, detail="Incorrect CAPTCHA")

    # Remove CAPTCHA once verified
    repo.soft_delete(id=captcha.id)
    return True