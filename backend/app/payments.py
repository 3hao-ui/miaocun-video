"""Stripe 支付（迭代六）：Checkout Session（一次性）+ Webhook 验签 + 幂等订单状态机。

安全要点：
- Webhook 必须 construct_event 验签，失败即拒；只认 checkout.session.* 事件；
- 金额/币种服务端固定（settings），前端不可篡改；success/cancel URL 由服务端
  基于请求 Origin 构造并校验协议，杜绝开放重定向；
- 幂等：订单在下单时即建 pending，webhook 按 stripe_session_id 去重，
  仅首次 pending→paid 迁移时叠加 VIP 时长（mark_order_paid 已 paid 直接 no-op）。
"""

import json
from urllib.parse import urlsplit

import stripe

from app import db, settings

PRODUCT_NAME = "秒存视频 VIP 会员（30 天）"


class PaymentError(Exception):
    pass


def _client() -> None:
    key = settings.stripe_secret_key()
    if not key:
        raise PaymentError("未配置 Stripe 密钥（backend/config.json 的 stripe_secret_key）")
    stripe.api_key = key


def _safe_base_url(origin: str | None, referer: str | None) -> str:
    """从 Origin/Referer 推导前端站点根，仅允许命中白名单的 http/https 来源，防开放重定向。"""
    allowed = set(settings.allowed_origins())
    for cand in (origin, referer):
        if not cand:
            continue
        parts = urlsplit(cand.strip())
        if parts.scheme in ("http", "https") and parts.netloc:
            base = f"{parts.scheme}://{parts.netloc}"
            if base in allowed:
                return base
    return settings.default_base_url()


def create_checkout_session(user: dict, origin: str | None, referer: str | None) -> dict:
    """为已登录用户创建一次性支付 Session，并落一条 pending 订单。

    返回 {order_id, session_id, url}；url 即 Stripe 托管支付页地址。
    """
    _client()
    base = _safe_base_url(origin, referer)
    success_url = f"{base}/?vip_success=1"
    cancel_url = f"{base}/?vip_canceled=1"
    try:
        session = stripe.checkout.Session.create(
            mode="payment",
            client_reference_id=user["id"],
            customer_email=user["email"],
            metadata={"user_id": user["id"]},
            line_items=[
                {
                    "quantity": 1,
                    "price_data": {
                        "currency": settings.VIP_CURRENCY,
                        "unit_amount": settings.VIP_PRICE_CENTS,
                        "product_data": {"name": PRODUCT_NAME},
                    },
                }
            ],
            success_url=success_url,
            cancel_url=cancel_url,
        )
    except stripe.StripeError as exc:  # noqa: PERF203
        raise PaymentError(f"创建支付会话失败：{exc}") from exc

    db.create_order(
        user_id=user["id"],
        amount=settings.VIP_PRICE_CENTS,
        currency=settings.VIP_CURRENCY,
        stripe_session_id=session.id,
        stripe_payment_intent=getattr(session, "payment_intent", None),
    )
    return {"order_id": session.id, "session_id": session.id, "url": session.url}


def _activate_from_session(session: dict) -> dict:
    """幂等地据已完成的 Session（plain dict）激活 VIP；返回处理结果摘要。"""
    session_id = session.get("id")
    payment_intent = session.get("payment_intent")

    order = db.get_order_by_session(session_id)
    # 订单缺失兜底：用 metadata/client_reference_id 补建（极少见，如手动在后台建的会话）
    if not order:
        user_id = (session.get("metadata") or {}).get("user_id") or session.get("client_reference_id")
        if not user_id:
            return {"handled": False, "reason": "no_order_no_user"}
        db.create_order(
            user_id=user_id,
            amount=session.get("amount_total") or settings.VIP_PRICE_CENTS,
            currency=session.get("currency") or settings.VIP_CURRENCY,
            stripe_session_id=session_id,
            stripe_payment_intent=payment_intent,
        )

    result = db.mark_order_paid(session_id, payment_intent)
    if not result["transitioned"]:
        # 已处理过的重复回调（或订单不存在），幂等返回成功
        return {"handled": True, "reason": "already_processed", "order": result["order"]}
    order = result["order"]
    new_expiry = db.extend_vip(order["user_id"], settings.VIP_DAYS)
    return {"handled": True, "reason": "activated", "order": order, "vip_expires_at": new_expiry}


def handle_webhook(payload: bytes, sig_header: str | None) -> dict:
    """验签并处理 Stripe Webhook。验签失败抛 PaymentError（由 API 层转 400）。

    construct_event 仅用于验签；验签通过后直接解析原始 JSON（已可信）为 plain dict，
    避免 StripeObject / dict 混合访问的歧义。
    """
    secret = settings.stripe_webhook_secret()
    if not secret:
        raise PaymentError("未配置 Stripe Webhook 密钥（stripe_webhook_secret）")
    try:
        stripe.Webhook.construct_event(payload, sig_header, secret)
    except ValueError as exc:
        raise PaymentError(f"Webhook 载荷无效：{exc}") from exc
    except stripe.SignatureVerificationError as exc:
        raise PaymentError(f"Webhook 签名校验失败：{exc}") from exc

    try:
        event = json.loads(payload)
    except (ValueError, TypeError) as exc:
        raise PaymentError(f"Webhook JSON 解析失败：{exc}") from exc

    etype = event.get("type")
    obj = (event.get("data") or {}).get("object") or {}

    if etype == "checkout.session.completed":
        status = obj.get("status")
        payment_status = obj.get("payment_status")
        # mode=payment 时 completed 即支付成功；防御性再判一次 payment_status
        if status == "complete" and payment_status in (None, "paid"):
            return _activate_from_session(obj)
        return {"handled": False, "reason": f"session_status_{status}_{payment_status}"}

    if etype == "checkout.session.expired":
        session_id = obj.get("id")
        order = db.get_order_by_session(session_id) if session_id else None
        if order and order["status"] == "pending":
            with db.connect() as conn:
                conn.execute(
                    "UPDATE orders SET status = 'expired' WHERE stripe_session_id = ?",
                    (session_id,),
                )
            return {"handled": True, "reason": "expired"}
        return {"handled": False, "reason": "expired_noop"}

    return {"handled": False, "reason": f"ignored_{etype}"}
