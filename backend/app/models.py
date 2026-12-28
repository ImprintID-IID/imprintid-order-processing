"""Database tables. Every status change and security action also writes an add-only history row."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_N_label)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        list[Any]: JSONB,
        Decimal: Numeric(14, 4),
    }


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4)


def created() -> Mapped[datetime]:
    return mapped_column(server_default=func.now())


# ---- Accounts ----
class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("username = lower(username)", name="username_lower"),
        CheckConstraint("status in ('pending','active','deactivated','deleted')", name="status"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    username: Mapped[str] = mapped_column(String(30), unique=True)
    full_name: Mapped[str] = mapped_column(String(120))
    # Contact detail only. It may repeat, because employees share mailboxes. Never proves identity.
    email: Mapped[str | None] = mapped_column(String(254))
    role: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    locked_by_admin_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = created()
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    last_login_at: Mapped[datetime | None]
    preferences: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default="{}")

    credential: Mapped["UserCredential | None"] = relationship(back_populates="user", uselist=False)
    mfa: Mapped["MfaMethod | None"] = relationship(back_populates="user", uselist=False)
    avatar: Mapped["UserAvatar | None"] = relationship(uselist=False)


class UserAvatar(Base):
    """The picture or color a person chose for their profile."""

    __tablename__ = "user_avatars"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    color: Mapped[int | None]
    image: Mapped[bytes | None] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = created()


class UserCredential(Base):
    __tablename__ = "user_credentials"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    must_change: Mapped[bool] = mapped_column(Boolean, default=True)
    temporary_expires_at: Mapped[datetime | None]
    changed_at: Mapped[datetime] = created()
    user: Mapped[User] = relationship(back_populates="credential")


class MfaMethod(Base):
    __tablename__ = "mfa_methods"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True)
    secret_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    confirmed_at: Mapped[datetime | None]
    last_used_step: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = created()
    user: Mapped[User] = relationship(back_populates="mfa")


class RecoveryCode(Base):
    __tablename__ = "recovery_codes"
    __table_args__ = (UniqueConstraint("user_id", "code_hash"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    code_hash: Mapped[str] = mapped_column(String(64))
    used_at: Mapped[datetime | None]


class UserSession(Base):
    __tablename__ = "user_sessions"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = created()
    last_seen_at: Mapped[datetime] = created()
    mfa_verified_at: Mapped[datetime | None]
    # Set once every sign-in step is finished. Until then the session can only finish signing in.
    activated_at: Mapped[datetime | None]
    ip: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(300))
    ended_at: Mapped[datetime | None]
    end_reason: Mapped[str | None] = mapped_column(String(40))


class LoginThrottle(Base):
    """Failure counters. The key is a keyed hash, so typed usernames aren't stored."""

    __tablename__ = "login_throttles"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    failures: Mapped[int] = mapped_column(Integer)
    window_started_at: Mapped[datetime]
    locked_until: Mapped[datetime | None]


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_actor", "actor_id", "at"),
        Index("ix_audit_target", "target_type", "target_id", "at"),
        Index("ix_audit_at", "at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = created()
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(60), index=True)
    target_type: Mapped[str | None] = mapped_column(String(30))
    target_id: Mapped[str | None] = mapped_column(String(60))
    details: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default="{}")
    ip: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(300))


# ---- Intake ----
class DailyCounter(Base):
    __tablename__ = "daily_counters"

    name: Mapped[str] = mapped_column(String(10), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    value: Mapped[int]


class Document(Base):
    """An uploaded original. It is never changed after upload."""

    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = uuid_pk()
    uploaded_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    extension: Mapped[str] = mapped_column(String(8))
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    storage_key: Mapped[str] = mapped_column(String(120), unique=True)
    created_at: Mapped[datetime] = created()


class Batch(Base):
    __tablename__ = "batches"
    __table_args__ = (UniqueConstraint("submitted_by", "idempotency_key"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    reference: Mapped[str] = mapped_column(String(30), unique=True)
    submitted_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    idempotency_key: Mapped[str] = mapped_column(String(80))
    source: Mapped[str] = mapped_column(String(20), default="web")
    created_at: Mapped[datetime] = created()


# ---- Orders ----
class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        Index("ix_orders_owner_created", "owner_id", "created_at"),
        Index("ix_orders_submitter_created", "submitted_by", "created_at"),
        Index("ix_orders_created", "created_at"),
        Index("ix_orders_status", "status"),
        Index("ix_orders_customer_po", "customer_no", "po_number_normalized"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    reference: Mapped[str] = mapped_column(String(30), unique=True)
    batch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("batches.id"), index=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), unique=True)
    submitted_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    # Who must act on it. Starts as the submitter; an Admin can reassign it.
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    source: Mapped[str] = mapped_column(String(20), default="web")

    status: Mapped[str] = mapped_column(String(20), default="submitted")
    status_changed_at: Mapped[datetime] = created()
    priority: Mapped[int] = mapped_column(Integer, default=0)
    customer_email: Mapped[str] = mapped_column(String(254))
    instructions: Mapped[str] = mapped_column(Text, default="")
    vendor_requested: Mapped[str | None] = mapped_column(String(30))
    vendor: Mapped[str | None] = mapped_column(String(30))

    # Saved results of finished steps, so a retry carries on from there.
    extraction: Mapped[dict[str, Any] | None]
    interpretation: Mapped[dict[str, Any] | None]
    # Decisions an employee made in review, such as {"not_duplicate": true}.
    decisions: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default="{}")

    po_number: Mapped[str | None] = mapped_column(String(80))
    po_number_normalized: Mapped[str | None] = mapped_column(String(80))
    customer_no: Mapped[str | None] = mapped_column(String(40))
    customer_name: Mapped[str | None] = mapped_column(String(200))
    ship_to: Mapped[dict[str, Any] | None]
    requested_delivery: Mapped[date | None] = mapped_column(Date)

    so_number: Mapped[str | None] = mapped_column(String(40), unique=True)
    so_url: Mapped[str | None] = mapped_column(String(500))
    order_value: Mapped[Decimal | None]
    creation_attempted_at: Mapped[datetime | None]

    pages: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Whether a person had to answer a question at least once
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    retried: Mapped[int] = mapped_column(Integer, default=0)
    failure_code: Mapped[str | None] = mapped_column(String(40))
    failure_message: Mapped[str | None] = mapped_column(String(500))
    can_retry: Mapped[bool] = mapped_column(Boolean, default=False)
    # Time queued or running. Waiting for a person isn't counted.
    processing_ms: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = created()
    completed_at: Mapped[datetime | None]

    document: Mapped[Document] = relationship()
    batch: Mapped[Batch] = relationship()
    owner: Mapped[User] = relationship(foreign_keys=[owner_id])
    submitter: Mapped[User] = relationship(foreign_keys=[submitted_by])
    lines: Mapped[list["OrderLine"]] = relationship(
        order_by="OrderLine.line_no", cascade="all, delete-orphan", back_populates="order"
    )
    issues: Mapped[list["OrderIssue"]] = relationship(order_by="OrderIssue.created_at", back_populates="order")


class OrderLine(Base):
    __tablename__ = "order_lines"
    __table_args__ = (UniqueConstraint("order_id", "line_no"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"))
    line_no: Mapped[int]
    # As written by the customer
    raw_code: Mapped[str] = mapped_column(String(120), default="")
    raw_description: Mapped[str] = mapped_column(String(500), default="")
    raw_color: Mapped[str] = mapped_column(String(120), default="")
    raw_size: Mapped[str] = mapped_column(String(60), default="")
    po_unit_price: Mapped[Decimal | None]
    imprint: Mapped[str] = mapped_column(String(500), default="")
    # As matched to Business Central. *_source says how: exact, mapping or employee.
    quantity: Mapped[Decimal | None]
    item_no: Mapped[str | None] = mapped_column(String(40))
    item_description: Mapped[str | None] = mapped_column(String(200))
    item_source: Mapped[str | None] = mapped_column(String(20))
    variant_code: Mapped[str | None] = mapped_column(String(40))
    variant_source: Mapped[str | None] = mapped_column(String(20))
    bc_unit_price: Mapped[Decimal | None]
    price_choice: Mapped[str | None] = mapped_column(String(10))
    order: Mapped[Order] = relationship(back_populates="lines")


class OrderIssue(Base):
    """One question for an employee."""

    __tablename__ = "order_issues"
    __table_args__ = (Index("ix_order_issues_order", "order_id", "resolved_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"))
    kind: Mapped[str] = mapped_column(String(30))
    line_no: Mapped[int | None]
    message: Mapped[str] = mapped_column(String(500))
    choices: Mapped[list[Any]] = mapped_column(default=list, server_default="[]")
    created_at: Mapped[datetime] = created()
    resolved_at: Mapped[datetime | None]
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    resolution: Mapped[dict[str, Any] | None]
    order: Mapped[Order] = relationship(back_populates="issues")


class OrderEvent(Base):
    __tablename__ = "order_events"
    __table_args__ = (
        Index(
            "ix_order_events_answers", "at",
            postgresql_where=text("from_status = 'needs_review' and actor_id is not null"),
            postgresql_include=["actor_id", "order_id"],
        ),
    )  # fmt: skip

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), index=True)
    at: Mapped[datetime] = created()
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(String(500), default="")
    attempt: Mapped[int] = mapped_column(Integer, default=0)


class OrderNote(Base):
    """An internal note. Never sent to Business Central or the customer."""

    __tablename__ = "order_notes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), index=True)
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = created()


class Job(Base):
    """The processing queue: one row per PO. Written in the same transaction as the order."""

    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_run_after", "run_after"),)

    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    priority: Mapped[int]
    queued_at: Mapped[datetime] = created()
    run_after: Mapped[datetime] = created()
    lease_token: Mapped[uuid.UUID | None]
    lease_until: Mapped[datetime | None]


class CodeMapping(Base):
    """What a customer calls something, and the approved Business Central code for it."""

    __tablename__ = "code_mappings"
    __table_args__ = (
        CheckConstraint("status in ('proposed','approved','rejected','retired')", name="status"),
        Index(
            "uq_code_mappings_approved",
            "kind",
            "customer_no",
            "item_no",
            "source_value",
            unique=True,
            postgresql_where="status = 'approved'",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    kind: Mapped[str] = mapped_column(String(20))  # customer_email, item, variant
    customer_no: Mapped[str] = mapped_column(String(40), default="")  # empty: applies to everyone
    item_no: Mapped[str] = mapped_column(String(40), default="")  # variants only
    source_value: Mapped[str] = mapped_column(String(300))
    target_code: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="proposed")
    proposed_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    proposed_at: Mapped[datetime] = created()
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("orders.id"))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None]


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_user", "user_id", "created_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("orders.id"))
    kind: Mapped[str] = mapped_column(String(30))
    text: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = created()
    read_at: Mapped[datetime | None]


class OutgoingEvent(Base):
    """An order result to send to Power Automate. next_try_at is empty once it is sent or given up."""

    __tablename__ = "outgoing_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"))
    payload: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = created()
    next_try_at: Mapped[datetime | None] = mapped_column(server_default=func.now(), index=True)
    sent_at: Mapped[datetime | None]
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    problem: Mapped[str] = mapped_column(String(300), default="", server_default="")


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[dict[str, Any]]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


# ---- Business Central simulator. Made-up records, kept apart in their own schema. ----
class SimCustomer(Base):
    __tablename__ = "customers"
    __table_args__ = {"schema": "bc_simulator"}

    number: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(254))


class SimItem(Base):
    __tablename__ = "items"
    __table_args__ = {"schema": "bc_simulator"}

    number: Mapped[str] = mapped_column(String(40), primary_key=True)
    description: Mapped[str] = mapped_column(String(200))
    vendor: Mapped[str] = mapped_column(String(30))
    vendor_item_no: Mapped[str] = mapped_column(String(40))
    unit_price: Mapped[Decimal]
    variants: Mapped[list[Any]]  # [{"code", "description"}]


class SimSalesOrder(Base):
    __tablename__ = "sales_orders"
    __table_args__ = {"schema": "bc_simulator"}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    reference: Mapped[str] = mapped_column(String(30), unique=True)
    customer_no: Mapped[str] = mapped_column(String(40))
    external_document_no: Mapped[str] = mapped_column(String(80))
    released: Mapped[bool] = mapped_column(Boolean, default=False)
    total: Mapped[Decimal]
    payload: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = created()
