"""Order notification settings, Web Push devices, and delivery logs."""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

# One store, one owner: every admin login (password or Telegram) shares the
# same notification profile. The column is kept for forward compatibility and
# to make ownership checks explicit.
DEFAULT_ADMIN_ID = 0


class NotificationSettings(Base):
    __tablename__ = "notification_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    admin_id: Mapped[int] = mapped_column(Integer, default=DEFAULT_ADMIN_ID, unique=True, index=True)

    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    sound_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    selected_sound: Mapped[str] = mapped_column(String(40), default="classic_bell")
    volume: Mapped[int] = mapped_column(Integer, default=80)

    notify_new_orders: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_cancelled_orders: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_status_changes: Mapped[bool] = mapped_column(Boolean, default=True)

    repeat_signal: Mapped[int] = mapped_column(Integer, default=1)
    repeat_interval_seconds: Mapped[int] = mapped_column(Integer, default=15)

    # VAPID keys. They are generated once and stored in PostgreSQL when the
    # environment variables are not provided. The private key is never returned
    # by any API endpoint.
    vapid_public_key: Mapped[str] = mapped_column(Text, default="")
    vapid_private_key: Mapped[str] = mapped_column(Text, default="")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class PushDevice(Base):
    __tablename__ = "push_devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    admin_id: Mapped[int] = mapped_column(Integer, default=DEFAULT_ADMIN_ID, index=True)

    device_name: Mapped[str] = mapped_column(String(120), default="")
    device_type: Mapped[str] = mapped_column(String(20), default="other")

    endpoint: Mapped[str] = mapped_column(String(600), unique=True, index=True)
    p256dh: Mapped[str] = mapped_column(String(300), default="")
    auth: Mapped[str] = mapped_column(String(200), default="")

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    user_agent: Mapped[str] = mapped_column(String(400), default="")
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class NotificationLog(Base):
    __tablename__ = "notification_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    admin_id: Mapped[int] = mapped_column(Integer, default=DEFAULT_ADMIN_ID, index=True)
    order_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)

    notification_type: Mapped[str] = mapped_column(String(40), default="test")
    title: Mapped[str] = mapped_column(String(200), default="")
    message: Mapped[str] = mapped_column(Text, default="")

    delivery_status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    sent_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)

    # JSON payload kept so a temporary push failure can be retried safely.
    payload: Mapped[str] = mapped_column(Text, default="")
    last_error: Mapped[str] = mapped_column(Text, default="")
    dedupe_key: Mapped[str | None] = mapped_column(
        String(160), nullable=True, unique=True, index=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
