from pydantic import EmailStr

from src.email.renderer import render_template
from src.email.sender import send_email


class EmailTemplateService:
    """
    Centralized email template service
    """

    @staticmethod
    def send_password_reset(
        to_email: EmailStr,
        user_name: str,
        reset_code: str,
        validity_minutes: int = 60, #FIXME MAKE IT DAYNAMIC
    ) -> None:
        html = render_template(
            "password_reset.html",
            {
                "user_name": user_name,
                "reset_code": reset_code,
                "validity_minutes": validity_minutes,
            },
        )

        send_email(
            to_email=to_email,
            subject="Password Reset Code",
            message=html,
        )

    @staticmethod
    def send_user_created(
        to_email: EmailStr,
        user_name: str,
        temporary_password: str,
    ) -> None:
        html = render_template(
            "user_created.html",
            {
                "user_name": user_name,
                "email": to_email,
                "temporary_password": temporary_password,
            },
        )

        send_email(
            to_email=to_email,
            subject="Your Account Has Been Created",
            message=html,
        )

    @staticmethod
    def send_document_expired(
        to_email: EmailStr,
        document_name: str,
        expired_at: str,
        rejection_reason: str = "Document expired",
    ) -> None:
        html = render_template(
            "document_expired.html",
            {
                "document_name": document_name,
                "expired_at": expired_at,
                "rejection_reason": rejection_reason,
            },
        )

        send_email(
            to_email=to_email,
            subject="Document Expired",
            message=html,
        )



    @staticmethod
    def send_shipment_created(
        to_email: EmailStr,
        shipper_name: str,
        tracking_number: str,
        origin: str,
        destination: str,
        pickup_date: str,
        delivery_date: str,
        status: str,
    ) -> None:
        html = render_template(
            "shipment_created.html",
            {
                "shipper_name": shipper_name,
                "tracking_number": tracking_number,
                "origin": origin,
                "destination": destination,
                "pickup_date": pickup_date,
                "delivery_date": delivery_date,
                "status": status,
            },
        )

        send_email(
            to_email=to_email,
            subject=f"Shipment Created - {tracking_number}",
            message=html,
        )



    @staticmethod
    def send_price_requested(
        to_email: EmailStr,
        shipper_name: str,
        tracking_number: str,
        container_count: int,
        origin: str,
        destination: str,
        pickup_date: str,
        delivery_date: str,
    ) -> None:
        html = render_template(
            "shipment_price_requested.html",
            {
                "shipper_name": shipper_name,
                "tracking_number": tracking_number,
                "container_count": container_count,
                "origin": origin,
                "destination": destination,
                "pickup_date": pickup_date,
                "delivery_date": delivery_date,
            },
        )

        send_email(
            to_email=to_email,
            subject=f"Price Requested - {tracking_number}",
            message=html,
        )

    @staticmethod
    def send_price_confirmed(
        to_email: EmailStr,
        shipper_name: str,
        tracking_number: str,
        container_count: int,
        origin: str,
        destination: str,
        pickup_date: str,
        delivery_date: str,
        status: str,
    ) -> None:
        html = render_template(
            "shipment_price_confirmed.html",
            {
                "shipper_name": shipper_name,
                "tracking_number": tracking_number,
                "container_count": container_count,
                "origin": origin,
                "destination": destination,
                "pickup_date": pickup_date,
                "delivery_date": delivery_date,
                "status": status,
                "portal_url": "https://dev-shipper.wetruck.ai/",
            },
        )

        send_email(
            to_email=to_email,
            subject=f"Shipment Price Confirmed - {tracking_number}",
            message=html,
        )


    @staticmethod
    def send_ship_accepted(
        to_email: EmailStr,
        shipper_name: str,
        tracking_number: str,
        ship_item_count: int,
        origin: str,
        destination: str,
        pickup_date: str,
        delivery_date: str,
        status: str,
    ) -> None:
        html = render_template(
            "shipment_accepted_by_shipper.html",
            {
                "shipper_name": shipper_name,
                "tracking_number": tracking_number,
                "ship_item_count": ship_item_count,
                "origin": origin,
                "destination": destination,
                "pickup_date": pickup_date,
                "delivery_date": delivery_date,
                "status": status,
                "portal_url": "https://dev-shipper.wetruck.ai/",
            },
        )

        send_email(
            to_email=to_email,
            subject=f"Shipment Accepted - {tracking_number}",
            message=html,
        )

    @staticmethod
    def send_commission_notification(
        to_email: EmailStr,
        transporter_name: str,
        ship_tracking_number: str,
        ship_item_count: int,
        commission: str,
        vat: str,
        total: str,
    ) -> None:
        html = render_template(
            "commission_notification.html",
            {
                "transporter_name": transporter_name,
                "ship_tracking_number": ship_tracking_number,
                "ship_item_count": ship_item_count,
                "commission": commission,
                "vat": vat,
                "total": total,
                "portal_url": "https://dev-transporter.wetruck.ai/",
            },
        )

        send_email(
            to_email=to_email,
            subject=f"Commission Assigned - {ship_tracking_number}",
            message=html,
        )


    @staticmethod
    def send_commission_paid(
        to_email: EmailStr,
        transporter_name: str,
        ship_tracking_number: str,
        ship_item_count: int,
        commission: str,
        vat: str,
        total: str,
    ) -> None:
        html = render_template(
            "commission_paid.html",
            {
                "transporter_name": transporter_name,
                "ship_tracking_number": ship_tracking_number,
                "ship_item_count": ship_item_count,
                "commission": commission,
                "vat": vat,
                "total": total,
                "portal_url": "https://dev-transporter.wetruck.ai/",
            },
        )
        send_email(
            to_email=to_email,
            subject=f"Commission Payment Received - {ship_tracking_number}",
            message=html,
        )

    @staticmethod
    def send_transporter_moving(
        to_email: EmailStr,
        shipper_name: str,
        transporter_name: str,
        ship_tracking_number: str,
        ship_item_count: int,
        origin: str,
        destination: str,
        pickup_date: str,
        delivery_date: str,
    ) -> None:
        html = render_template(
            "transporter_moving.html",
            {
                "shipper_name": shipper_name,
                "transporter_name": transporter_name,
                "ship_tracking_number": ship_tracking_number,
                "ship_item_count": ship_item_count,
                "origin": origin,
                "destination": destination,
                "pickup_date": pickup_date,
                "delivery_date": delivery_date,
                "portal_url": "https://dev-shipper.wetruck.ai/",
            },
        )
        send_email(
            to_email=to_email,
            subject=f"Transporter Moving to Pickup - {ship_tracking_number}",
            message=html,
        )

    @staticmethod
    def send_ship_completed_notification(
        to_email: EmailStr,
        shipper_name: str,
        ship_tracking_number: str,
        ship_item_count: int,
        origin: str,
        destination: str,
        delivery_date: str,
    ) -> None:
        html = render_template(
            "ship_completed.html",
            {
                "shipper_name": shipper_name,
                "ship_tracking_number": ship_tracking_number,
                "ship_item_count": ship_item_count,
                "origin": origin,
                "destination": destination,
                "delivery_date": delivery_date,
                "portal_url": "https://dev-shipper.wetruck.ai/",
            },
        )
        send_email(
            to_email=to_email,
            subject=f"Shipment Completed - {ship_tracking_number}",
            message=html,
        )