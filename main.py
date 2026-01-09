# backend/main.py
from fastapi import FastAPI, Form, HTTPException
from fastapi.responses import StreamingResponse
from captcha.image import ImageCaptcha
import io, uuid, random, string

app = FastAPI()

# In-memory store for CAPTCHA solutions
# Production: replace with Redis/DB with TTL
captcha_store = {}

def generate_captcha_text(length=5):
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=length))

@app.get("/captcha")
def get_captcha():
    """
    Generate a new CAPTCHA image and return it with a unique captcha_id
    """
    captcha_text = generate_captcha_text()
    captcha_id = str(uuid.uuid4())

    image = ImageCaptcha(width=280, height=90)
    data = image.generate(captcha_text)

    # Store CAPTCHA solution
    captcha_store[captcha_id] = captcha_text

    return StreamingResponse(data, media_type="image/png", headers={"X-Captcha-Id": captcha_id})

@app.post("/verify-captcha")
def verify_captcha(captcha_id: str = Form(...), captcha_solution: str = Form(...)):
    """
    Verify the CAPTCHA solution
    """
    correct_solution = captcha_store.get(captcha_id)
    if not correct_solution:
        raise HTTPException(status_code=400, detail="Invalid CAPTCHA ID")

    if captcha_solution.upper() != correct_solution.upper():
        raise HTTPException(status_code=400, detail="Incorrect CAPTCHA")

    # Remove CAPTCHA once verified
    del captcha_store[captcha_id]
    return {"success": True, "message": "CAPTCHA verified"}

# Example Login Endpoint (requires CAPTCHA verification first)
@app.post("/login")
def login(
    username: str = Form(...),
    password: str = Form(...),
    captcha_id: str = Form(...),
    captcha_solution: str = Form(...)
):
    # Verify CAPTCHA first
    verify_captcha(captcha_id, captcha_solution)

    # Replace with real authentication
    if username == "test" and password == "password":
        return {"success": True, "message": "Logged in!"}
    raise HTTPException(status_code=401, detail="Invalid credentials")

# Example Forgot Password Endpoint
@app.post("/forgot-password")
def forgot_password(
    email: str = Form(...),
    captcha_id: str = Form(...),
    captcha_solution: str = Form(...)
):
    # Verify CAPTCHA first
    verify_captcha(captcha_id, captcha_solution)

    # Replace with real password reset logic
    return {"success": True, "message": f"Password reset link sent to {email}"}
