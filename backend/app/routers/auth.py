"""账号认证、额度查询与 Stripe 支付路由。"""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app import auth, db, payments, settings
from app.routers.ai import mindmap_remaining, summary_remaining
from app.services import media

router = APIRouter()


class RegisterRequest(BaseModel):
    email: str
    password: str


class LoginRequest(BaseModel):
    email: str
    password: str


@router.post("/api/register")
def register(req: RegisterRequest, request: Request):
    media.check_rate_limit(request, "register", 10, 600)
    user = auth.register(req.email, req.password)
    return {"token": auth.create_token(user["id"]), "user": auth.public_user(user)}


@router.post("/api/login")
def login(req: LoginRequest, request: Request):
    media.check_rate_limit(request, "login", 20, 600)
    user = auth.login(req.email, req.password)
    return {"token": auth.create_token(user["id"]), "user": auth.public_user(user)}


@router.get("/api/me")
def me(request: Request):
    """未登录返回 {logged_in: false}（200，便于前端静默探测）；登录返回账号+VIP+额度。"""
    user = auth.get_current_user(request)
    if not user:
        return {"logged_in": False}
    vip = db.is_vip(user)
    return {
        "logged_in": True,
        "user": auth.public_user(user),
        "vip": vip,
        "summary_remaining": summary_remaining(user, vip),
        "free_summary_per_day": settings.FREE_SUMMARY_PER_DAY,
        "mindmap_remaining": mindmap_remaining(user, vip),
        "free_mindmap_per_day": settings.FREE_MINDMAP_PER_DAY,
    }


@router.get("/api/orders")
def orders(request: Request):
    user = auth.require_user(request)
    return {"orders": db.list_orders(user["id"])}


@router.post("/api/checkout")
def checkout(request: Request):
    """为当前登录用户创建 Stripe 一次性支付会话，返回托管支付页 URL。"""
    user = auth.require_user(request)
    try:
        session = payments.create_checkout_session(
            user, request.headers.get("origin"), request.headers.get("referer")
        )
    except payments.PaymentError as exc:
        raise HTTPException(503, str(exc))
    return session


@router.post("/api/webhooks/stripe")
async def stripe_webhook(request: Request):
    """Stripe 回调：必须用原始 body 验签（不能用解析后的 JSON）。"""
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature")
    try:
        result = payments.handle_webhook(payload, sig_header)
    except payments.PaymentError as exc:
        raise HTTPException(400, str(exc))
    return {"received": True, **result}
