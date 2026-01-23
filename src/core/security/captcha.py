from datetime import UTC, datetime, timedelta
from fastapi import Depends, HTTPException
from fastapi.responses import StreamingResponse
import io, uuid, random, string

from typing import Tuple

from src.api.schemas.captcha import CaptchaData
from src.models.models import Captcha
from src.repositories.captcha_repository import CaptchaRepository
from src.repositories.dependencies import get_repository
from src.core.settings.settings import settings

captcha_text_lenght = 6
def generate_captcha_text() -> CaptchaData:
    return CaptchaData(
        captcha_id=str(uuid.uuid4()),
        captcha_text=''.join(
            random.choices(string.ascii_uppercase + string.digits, k=captcha_text_lenght)
        )
    )

def get_captcha(captcha_data: CaptchaData, repo: CaptchaRepository = Depends(get_repository(CaptchaRepository)))-> CaptchaData:
    """
    Generate a new CAPTCHA image and return it with a unique captcha_id
    """
    
    new_captcha = Captcha(
        captcha_id = captcha_data.captcha_id,
        solution = captcha_data.captcha_text,
        expires_at = datetime.now(UTC) + timedelta(seconds=60)
    )
    repo.create(obj_in=new_captcha.to_dict(include_solution=True))

    return captcha_data

def verify_captcha(captcha_id: str, solution: str, repo: CaptchaRepository = Depends(get_repository(CaptchaRepository))):
    """
    Verify the CAPTCHA solution
    """

    if not settings.require_captcha:
        return
    
    captcha = repo.get_captcha_by_id(captcha_id=captcha_id)
    if not captcha:
        raise HTTPException(status_code=400, detail="Invalid CAPTCHA ID")

    if solution.upper() != captcha.solution.upper():
        raise HTTPException(status_code=400, detail="Incorrect CAPTCHA")

    # Remove CAPTCHA once verified
    repo.hard_delete(id=captcha.id)
    return True