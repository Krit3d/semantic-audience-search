"""
SQLAlchemy models for accounts, content, and comments tables.
"""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    Integer,
    LargeBinary,
    Numeric,
    DateTime,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Base class for declarative models."""

    pass


def get_platform_id_default(context):
    """Dynamic default for platform_id: extracts 'id' from insert parameters and casts to string."""
    params = context.get_current_parameters()
    return str(params.get('id')) if params.get('id') is not None else None


class Account(Base):
    """Table storing platform account information (e.g., Telegram channels)."""

    __tablename__ = "accounts"
    __table_args__ = (
        Index(
            "idx_accounts_raw_metadata_gin",
            "raw_metadata",
            postgresql_using="gin",
            postgresql_ops={"raw_metadata": "jsonb_path_ops"},
        ),
        Index(
            "uq_accounts_platform_username_lower",
            "platform",
            func.lower(text("username")),
            unique=True,
            postgresql_where=text("username IS NOT NULL AND username != ''"),
        ),
        Index(
            "uq_accounts_platform_id_lower",
            "platform",
            func.lower(text("platform_id")),
            unique=True,
            postgresql_where=text("platform_id IS NOT NULL AND platform_id != ''"),
        ),
        Index(
            "idx_accounts_processing_batch",
            "status",
            "processing_batch",
            postgresql_where=text("processing_batch IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        comment="Platform account ID (e.g., Telegram channel ID, can be negative for supergroups)",
    )
    platform: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        index=True,
        default='TELEGRAM',
        comment="Platform name (e.g., 'TELEGRAM', 'YOUTUBE')",
    )
    platform_id: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        index=True,
        default=get_platform_id_default,
        comment="Account ID on the platform (as string)",
    )
    username: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        index=True,
        comment="Account username without @",
    )
    title: Mapped[str] = mapped_column(
        String(255), nullable=False, comment="Account title/name"
    )
    description: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="Account description"
    )
    subscribers_count: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="Number of subscribers (may be hidden)"
    )
    access_hash: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
        comment="Platform-specific access hash for direct entity resolving",
    )

    status: Mapped[str] = mapped_column(
        String(50),
        default="pending",
        server_default="pending",
        nullable=False,
        index=True,
        comment="Lifecycle status: pending, processing, parsed, rejected, verified",
    )
    is_author_blog: Mapped[bool | None] = mapped_column(
        Boolean,
        nullable=True,
        comment="True if account has video notes or author keywords",
    )
    processing_batch: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="Chunk identifier assigned when account is promoted to 'verified'. NULL for legacy batches processed before batching was introduced",
    )

    raw_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="Arbitrary raw metadata of the author account for OpenSPG domain processing",
    )

    category_id: Mapped[str | None] = mapped_column(
        String(50), nullable=True, index=True,
        comment="Hard unique category ID from IAB 3.1 taxonomy (e.g., '653' for dentists). B-Tree indexed for fast filtering",
    )
    category_path: Mapped[str | None] = mapped_column(
        String(512), nullable=True,
        comment="Full category breadcrumb (e.g., 'Medical Health > Dental Health'). Used for UI display and parent category search",
    )
    category_extension: Mapped[str | None] = mapped_column(
        String(100), nullable=True,
        comment="IAB taxonomy extension metadata (e.g., 'SCD' for Special Category Data to handle privacy compliance)",
    )
    explanation: Mapped[str | None] = mapped_column(
        Text, nullable=True,
        comment="Pre-generated author expertise description in Russian for UI display per specification requirements",
    )
    static_avg_er: Mapped[float | None] = mapped_column(
        Float, nullable=True,
        comment="Pre-calculated average engagement rate from the author's last posts. Avoids heavy runtime aggregations during search",
    )

    country: Mapped[str | None] = mapped_column(
        String(2), nullable=True, index=True,
        comment="ISO 3166-1 alpha-2 country code of the author",
    )
    city: Mapped[str | None] = mapped_column(
        String(100), nullable=True, index=True,
        comment="Normalized city name of the author",
    )
    gender: Mapped[str | None] = mapped_column(
        String(20), nullable=True, index=True,
        comment="Author gender: 'male', 'female', 'duo', 'neutral' or 'unknown'",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        comment="Timestamp when the record was first inserted",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
        comment="Timestamp of the last record update",
    )

    # Relationship back to content
    content: Mapped[list["Content"]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )
    comments: Mapped[list["Comment"]] = relationship(
        back_populates="account"
    )
    messages: Mapped[list["CreatorMessage"]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )
    shortlists: Mapped[list["UserShortlist"]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Account(id={self.id}, platform={self.platform}, platform_id={self.platform_id})>"


class Content(Base):
    """Table storing content from platform accounts (e.g., Telegram posts)."""

    __tablename__ = "content"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "platform_content_id", name="uq_content_account_platform_id"
        ),
        Index(
            "idx_content_raw_metadata_gin",
            "raw_metadata",
            postgresql_using="gin",
            postgresql_ops={"raw_metadata": "jsonb_path_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
        comment="Surrogate primary key",
    )
    account_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("accounts.id", ondelete="CASCADE"),
        nullable=False,
        comment="Foreign key referencing the account",
    )
    # Relationship to Account for eager loading and access to account data
    account: Mapped["Account"] = relationship(
        back_populates="content",
        lazy="joined",
    )
    message_id: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
        comment="Platform message ID (unique within an account, nullable for non-Telegram platforms)",
    )
    platform_content_id: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="Content ID on the platform (as string)",
    )

    content: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="Text content of the post"
    )
    transcription: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="Transcribed text from media"
    )
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
        comment="Publication date of the content on the platform",
    )

    is_embedded: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        comment="True if vector embeddings are generated",
    )
    graph_status: Mapped[int] = mapped_column(
        SmallInteger,
        default=0,
        server_default="0",
        nullable=False,
        comment="0=pending, 1=processing, 2=graphed, 3=failed",
    )

    is_enriched: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        index=True,
        comment="Marker for content readiness. Worker processes only posts with is_enriched=False, then marks as True after handling. Enables efficient incremental pipeline without reprocessing",
    )

    views: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="Number of views"
    )
    comments_count: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="Number of comments"
    )
    shares_count: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="Number of shares/reposts"
    )
    reactions_count: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="Number of reactions (likes)"
    )

    # OpenSPG Knowledge Graph metadata fields
    fwd_from_channel_id: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
        index=True,
        comment="Forwarded from channel ID",
    )
    grouped_id: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
        index=True,
        comment="Grouped ID for grouped messages",
    )
    has_media: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        index=True,
        comment="Whether the content contains media",
    )

    # JSONB raw_metadata column for OpenSPG raw metadata extraction
    # Stores arbitrary nested attributes for different domains (it-sector, finance, blogging, etc.)
    raw_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="Arbitrary raw metadata for OpenSPG domain processing",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        comment="Timestamp when the content was first saved",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
        comment="Timestamp of the last update (metrics/content)",
    )

    # Relationship to comments
    comments: Mapped[list["Comment"]] = relationship(
        back_populates="content", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Content(account_id={self.account_id}, message_id={self.message_id})>"


class Comment(Base):
    """Table storing comments on content."""

    __tablename__ = "comments"
    __table_args__ = (
        UniqueConstraint(
            "content_id", "platform_comment_id", name="uq_comment_content_platform"
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=True,
        comment="Surrogate primary key",
    )
    content_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("content.id", ondelete="CASCADE"),
        nullable=False,
        comment="Foreign key referencing the content",
    )
    # Relationship to Content
    content: Mapped["Content"] = relationship(
        back_populates="comments",
        lazy="joined",
    )
    account_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("accounts.id", ondelete="SET NULL"),
        nullable=True,
        comment="Foreign key referencing the comment author account",
    )
    # Relationship to Account (comment author)
    account: Mapped["Account | None"] = relationship(
        back_populates="comments",
    )
    platform_comment_id: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="Comment ID on the platform (as string)",
    )
    text: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="Text content of the comment"
    )
    author_id: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
        comment="Platform ID of the comment author",
    )
    author_username: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Username of the comment author",
    )
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="Publication date of the comment on the platform",
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        comment="Timestamp when the comment was first saved",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
        comment="Timestamp of the last update",
    )

    def __repr__(self) -> str:
        return f"<Comment(content_id={self.content_id}, platform_comment_id={self.platform_comment_id})>"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    full_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    instagram_username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default="true",
        nullable=False,
    )
    is_admin: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    subscription_status: Mapped[str] = mapped_column(
        String(20),
        default="trial",
        server_default="trial",
        nullable=False,
    )
    subscription_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    gateway_subscription_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    billing_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    billing_phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    trial_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    trial_reminder_3d_sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    trial_reminder_1d_sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    plan_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("subscription_plans.id", ondelete="SET NULL"),
        nullable=True,
    )
    dialogs_monthly_limit_override: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="Per-user monthly dialog limit; NULL uses the subscription plan limit",
    )

    plan: Mapped["SubscriptionPlan | None"] = relationship()

    messages: Mapped[list["CreatorMessage"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    shortlists: Mapped[list["UserShortlist"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    tickets: Mapped[list["Ticket"]] = relationship(
        back_populates="user"
    )

    def __repr__(self) -> str:
        return f"<User(id={self.id}, email={self.email})>"


class UserOutreachPolicy(Base):
    """Flexible per-user delivery policy without adding columns for every new option."""

    __tablename__ = "user_outreach_policies"

    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    policy: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )


class Deal(Base):
    __tablename__ = "deals"
    __table_args__ = (
        CheckConstraint(
            "communication_state IN ('active', 'interrupted', 'recontact_required', 'resumed', 'no_channel')",
            name="ck_deals_communication_state",
        ),
        Index("ix_deals_user_stage", "user_id", "stage"),
        Index("ix_deals_user_account", "user_id", "account_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    account_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    parent_deal_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("deals.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    stage: Mapped[int] = mapped_column(
        SmallInteger,
        default=1,
        server_default="1",
        nullable=False,
        index=True,
    )
    budget: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )
    type: Mapped[str] = mapped_column(
        String(50),
        default="Stories",
        server_default="Stories",
        nullable=False,
    )
    brand_name: Mapped[str | None] = mapped_column(
        String(255), nullable=True, default=None
    )
    pub_date: Mapped[str | None] = mapped_column(
        String(50), nullable=True, default=None
    )
    terms: Mapped[str | None] = mapped_column(Text, nullable=True, default=None)
    brand_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("brands.id", ondelete="SET NULL"), nullable=True, index=True)
    communication_state: Mapped[str] = mapped_column(String(30), default="no_channel", server_default="no_channel", nullable=False)
    primary_thread_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("threads.id", ondelete="SET NULL"), nullable=True, index=True)
    last_contact_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    instagram_account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("user_instagram_accounts.id", ondelete="SET NULL"), nullable=True, index=True)
    instagram_deletion_archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stage_before_instagram_deletion: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    user: Mapped["User"] = relationship()
    account: Mapped["Account"] = relationship(lazy="joined")
    messages: Mapped[list["CreatorMessage"]] = relationship(back_populates="deal")


class CreatorMessage(Base):
    __tablename__ = "creator_messages"
    __table_args__ = (
        Index(
            "ix_creator_messages_user_account_created",
            "user_id",
            "account_id",
            "created_at",
        ),
        CheckConstraint(
            "delivery_status IS NULL OR delivery_status IN ('pending', 'queued', 'sent', 'failed', 'cancelled')",
            name="ck_creator_messages_delivery_status",
        ),
        Index("ix_creator_messages_deal_id", "deal_id"),
        Index("ix_creator_messages_account_channel", "account_id", "channel_type"),
        Index("ix_creator_messages_thread_created", "thread_id", "created_at", "id"),
        Index(
            "ix_creator_messages_telegram_sender_sent",
            "sender_account_id",
            text("COALESCE(sent_at, created_at)"),
            postgresql_where=text(
                "channel_type = 'telegram' AND sender_type = 'user'",
            ),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    account_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    deal_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("deals.id", ondelete="SET NULL"),
        nullable=True,
    )
    sender_type: Mapped[str] = mapped_column(String(20), nullable=False)
    sender_instagram_account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("user_instagram_accounts.id", ondelete="SET NULL"), nullable=True, index=True)
    thread_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("threads.id", ondelete="SET NULL"), nullable=True, index=True)
    sender_account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("sender_accounts.id", ondelete="SET NULL"), nullable=True, index=True)
    provider_queue_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    delivery_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    channel_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    channel_target: Mapped[str | None] = mapped_column(String(255), nullable=True)
    external_message_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    media_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    media_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    media_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    is_read: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        index=True,
    )

    user: Mapped["User"] = relationship(back_populates="messages")
    account: Mapped["Account"] = relationship(back_populates="messages")
    deal: Mapped["Deal | None"] = relationship(back_populates="messages")


class AutoOutreachJob(Base):
    __tablename__ = "auto_outreach_jobs"
    __table_args__ = (
        Index("ix_auto_outreach_jobs_status_created", "status", "created_at"),
        Index("ix_auto_outreach_jobs_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    brand_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("brands.id", ondelete="CASCADE"), nullable=False)
    deal_ids: Mapped[list[int]] = mapped_column(JSONB, nullable=False)
    message_keys: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending", nullable=False)
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    total_count: Mapped[int] = mapped_column(Integer, nullable=False)
    queued_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    failed_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UserShortlist(Base):
    __tablename__ = "user_shortlists"

    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
        comment="Foreign key referencing the user",
    )
    account_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("accounts.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
        comment="Foreign key referencing the account",
    )
    status: Mapped[str] = mapped_column(
        String(30),
        default="Свободен",
        server_default="Свободен",
        nullable=False,
        comment="Custom manager status (e.g., 'Свободен')",
    )
    notes: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="Manager custom notes for this shortlist entry",
    )
    instagram_deletion_account_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status_before_instagram_deletion: Mapped[str | None] = mapped_column(String(30), nullable=True)
    custom_cpm: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="Custom CPM override set by the manager",
    )
    source: Mapped[str] = mapped_column(
        String(20),
        default="search",
        server_default="search",
        nullable=False,
    )
    search_query: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="First two words of the user search query that led to this author",
    )
    is_shortlisted: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default="true",
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        comment="Timestamp when the record was first inserted",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
        comment="Timestamp of the last record update",
    )

    __table_args__ = (
        Index("ix_user_shortlists_user_created", "user_id", created_at.desc()),
        Index("ix_user_shortlists_user_status", "user_id", "status"),
        {"comment": "User shortlist mapping table with manager notes and custom status"},
    )

    user: Mapped["User"] = relationship(back_populates="shortlists")
    account: Mapped["Account"] = relationship(lazy="joined")


class Ticket(Base):
    __tablename__ = "tickets"
    __table_args__ = (
        CheckConstraint(
            "category IN ('bug', 'question', 'suggestion', 'other')",
            name="ck_tickets_category",
        ),
        CheckConstraint(
            "status IN ('new', 'in_progress', 'resolved', 'closed')",
            name="ck_tickets_status",
        ),
        Index("ix_tickets_status_created", "status", "created_at"),
        Index("ix_tickets_category_created", "category", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    category: Mapped[str] = mapped_column(String(20), nullable=False)
    subject: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    page_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20),
        default="new",
        server_default="new",
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    user: Mapped["User | None"] = relationship(back_populates="tickets")

    def __repr__(self) -> str:
        return f"<Ticket(id={self.id}, ticket_number={self.ticket_number}, status={self.status})>"


class Brand(Base):
    __tablename__ = "brands"
    __table_args__ = (
        Index("ix_brands_user_name", "user_id", "name"),
        CheckConstraint(
            "status IN ('Активен', 'Черновик')",
            name="ck_brands_status",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(
        String(120),
        default="Другое",
        server_default="Другое",
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default="Черновик",
        server_default="Черновик",
        nullable=False,
    )
    hue: Mapped[int] = mapped_column(
        SmallInteger,
        default=235,
        server_default="235",
        nullable=False,
    )
    desc: Mapped[str] = mapped_column(
        Text,
        default="",
        server_default="",
        nullable=False,
    )
    kb: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        server_default=text("'{}'::jsonb"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    user: Mapped["User"] = relationship()
    erid_records: Mapped[list["EridRecord"]] = relationship(back_populates="brand")


class EridRecord(Base):
    __tablename__ = "erid_records"
    __table_args__ = (
        CheckConstraint(
            "status IN ('Заполняют данные', 'Активен', 'Ожидает публикации', 'Опубликован', 'Архивирован')",
            name="ck_erid_records_status",
        ),
        CheckConstraint(
            "verdict IS NULL OR verdict IN ('ok', 'bad')",
            name="ck_erid_records_verdict",
        ),
        Index("ix_erid_records_user_status", "user_id", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    deal_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("deals.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    brand_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("brands.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[str] = mapped_column(
        String(30),
        default="Заполняют данные",
        server_default="Заполняют данные",
        nullable=False,
    )
    pub_link: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    verdict: Mapped[str | None] = mapped_column(String(10), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    user: Mapped["User"] = relationship()
    deal: Mapped["Deal | None"] = relationship(lazy="joined")
    brand: Mapped["Brand | None"] = relationship(back_populates="erid_records", lazy="joined")
    checks: Mapped[list["EridCheck"]] = relationship(
        back_populates="record", cascade="all, delete-orphan", order_by="EridCheck.checked_at"
    )


class EridCheck(Base):
    __tablename__ = "erid_checks"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    erid_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("erid_records.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
    result: Mapped[str] = mapped_column(String(500), nullable=False)
    checked_by: Mapped[str] = mapped_column(String(255), nullable=False)

    record: Mapped["EridRecord"] = relationship(back_populates="checks")


class Publication(Base):
    __tablename__ = "publications"
    __table_args__ = (
        CheckConstraint(
            "sync_status IN ('ok', 'syncing', 'waiting', 'error')",
            name="ck_publications_sync_status",
        ),
        Index("ix_publications_user_published", "user_id", "published_at"),
        Index("ix_publications_user_brand", "user_id", "brand_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    deal_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("deals.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    account_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    brand_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("brands.id", ondelete="SET NULL"),
        nullable=True,
    )
    platform: Mapped[str] = mapped_column(String(30), nullable=False)
    type: Mapped[str] = mapped_column(
        String(50),
        default="Пост",
        server_default="Пост",
        nullable=False,
    )
    text: Mapped[str] = mapped_column(
        Text,
        default="",
        server_default="",
        nullable=False,
    )
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    views: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    clicks: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    revenue: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    cost: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    erid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sync_status: Mapped[str] = mapped_column(
        String(20),
        default="waiting",
        server_default="waiting",
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )

    user: Mapped["User"] = relationship()
    account: Mapped["Account"] = relationship(lazy="joined")
    deal: Mapped["Deal | None"] = relationship(lazy="joined")
    brand: Mapped["Brand | None"] = relationship(lazy="joined")


class DiscoveryQuery(Base):
    __tablename__ = "discovery_queries"
    __table_args__ = (
        UniqueConstraint(
            "platform", "source", "query_text", name="uq_discovery_queries_platform_source_query"
        ),
        Index("idx_discovery_queries_exhausted", "platform", "exhausted"),
        {"comment": "Persistent state of creator discovery search queries (per-platform, per-source exhaustion tracking)"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    platform: Mapped[str] = mapped_column(String(50), nullable=False)
    source: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        comment="Discovery source: 'profiles_search' or 'reels_search'",
    )
    query_text: Mapped[str] = mapped_column(String(500), nullable=False)
    category: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Timestamp of the last discovery run for this query",
    )
    consecutive_misses: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
        comment="Count of consecutive runs that produced no new pending accounts",
    )
    exhausted: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        comment="True when the query is considered exhausted and must not be retried until cooldown passes",
    )
    exhausted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Timestamp when the query was marked exhausted",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    def __repr__(self) -> str:
        return f"<DiscoveryQuery(platform={self.platform}, source={self.source}, query={self.query_text!r}, exhausted={self.exhausted})>"


class SubscriptionPlan(Base):
    __tablename__ = "subscription_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    period_days: Mapped[int] = mapped_column(Integer, nullable=False)
    prodamus_plan_id: Mapped[str | None] = mapped_column(String(255), nullable=True, unique=True)
    payment_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default="true",
        nullable=False,
    )
    is_custom: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
    )
    limits: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        server_default=text("'{}'::jsonb"),
        nullable=False,
    )
    features: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        server_default=text("'{}'::jsonb"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )

    def __repr__(self) -> str:
        return f"<SubscriptionPlan(id={self.id}, name={self.name}, price={self.price})>"


class PaymentEvent(Base):
    __tablename__ = "payment_events"
    __table_args__ = (
        Index("uq_payment_events_event_key", "event_key", unique=True),
        Index("ix_payment_events_user_id", "user_id"),
        Index("ix_payment_events_received_at", "received_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_key: Mapped[str] = mapped_column(String(512), nullable=False)
    user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )

    user: Mapped["User | None"] = relationship()

    def __repr__(self) -> str:
        return f"<PaymentEvent(id={self.id}, event_type={self.event_type}, user_id={self.user_id})>"


class UserInstagramAccount(Base):
    __tablename__ = "user_instagram_accounts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('in_queue', 'needcheck', 'ok', 'bad_password', 'rate_limit_error', 'not_logged_in', 'not_logged_in_bad', 'email_code', 'error', 'deleted')",
            name="ck_user_instagram_accounts_status",
        ),
        CheckConstraint("country IS NULL OR country ~ '^[a-z]{2}$'", name="ck_user_instagram_accounts_country"),
        Index("ix_user_instagram_accounts_poll", "next_poll_at", "deleted_at"),
        Index("ix_user_instagram_accounts_lease", "lease_expires_at"),
        Index(
            "uq_user_instagram_accounts_active_login",
            "user_id",
            "normalized_login",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index(
            "uq_user_instagram_accounts_active_brand",
            "brand_id",
            unique=True,
            postgresql_where=text("brand_id IS NOT NULL AND deleted_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    brand_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("brands.id", ondelete="SET NULL"), nullable=True, index=True)
    login: Mapped[str] = mapped_column(String(254), nullable=False)
    normalized_login: Mapped[str] = mapped_column(String(254), nullable=False)
    country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    password_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    password_nonce: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="in_queue", server_default="in_queue", nullable=False)
    last_error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    billing: Mapped[str | None] = mapped_column(Text, nullable=True)
    promo: Mapped[str | None] = mapped_column(Text, nullable=True)
    remote_status: Mapped[str | None] = mapped_column(String(100), nullable=True)
    confirmation_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stuck_warning_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(100), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)

    user: Mapped["User"] = relationship()
    brand: Mapped["Brand | None"] = relationship()


class TelegramProxyEndpoint(Base):
    __tablename__ = "telegram_proxy_endpoints"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    url_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    url_nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    region: Mapped[str | None] = mapped_column(String(64), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)


class SenderAccount(Base):
    __tablename__ = "sender_accounts"
    __table_args__ = (
        CheckConstraint("country IS NULL OR country ~ '^[a-z]{2}$'", name="ck_sender_accounts_country"),
        CheckConstraint("platform <> ''", name="ck_sender_accounts_platform"),
        CheckConstraint("provider <> ''", name="ck_sender_accounts_provider"),
        Index("ix_sender_accounts_user_brand", "user_id", "brand_id"),
        Index("ix_sender_accounts_poll", "next_poll_at", "deleted_at"),
        Index("ix_sender_accounts_lease", "lease_expires_at"),
        Index(
            "ix_sender_accounts_rotation",
            "user_id",
            "platform",
            "deleted_at",
            "rotation_enabled",
            "last_assigned_at",
        ),
        Index(
            "uq_sender_accounts_active_platform_login",
            "platform",
            "normalized_login",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    brand_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("brands.id", ondelete="SET NULL"), nullable=True, index=True)
    legacy_account_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("user_instagram_accounts.id", ondelete="SET NULL"), nullable=True, unique=True)
    telegram_proxy_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("telegram_proxy_endpoints.id", ondelete="RESTRICT"), nullable=True, unique=True)
    platform: Mapped[str] = mapped_column(String(30), default="instagram", server_default="instagram", nullable=False)
    provider: Mapped[str] = mapped_column(String(30), default="bridgit", server_default="bridgit", nullable=False)
    login: Mapped[str] = mapped_column(String(254), nullable=False)
    normalized_login: Mapped[str] = mapped_column(String(254), nullable=False)
    country: Mapped[str | None] = mapped_column(String(2), nullable=True)
    password_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    password_nonce: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    auth_phone_code_hash_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    auth_phone_code_hash_nonce: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    auth_code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    auth_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="in_queue", server_default="in_queue", nullable=False)
    rotation_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    last_assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    billing: Mapped[str | None] = mapped_column(Text, nullable=True)
    promo: Mapped[str | None] = mapped_column(Text, nullable=True)
    remote_status: Mapped[str | None] = mapped_column(String(100), nullable=True)
    confirmation_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stuck_warning_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(100), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)

    user: Mapped["User"] = relationship()
    brand: Mapped["Brand | None"] = relationship()
    legacy_account: Mapped["UserInstagramAccount | None"] = relationship()


class ChannelIdentity(Base):
    __tablename__ = "channel_identities"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'blocked', 'deleted', 'replaced', 'pending_verification')", name="ck_channel_identities_status"),
        CheckConstraint("platform <> ''", name="ck_channel_identities_platform"),
        Index("ix_channel_identities_author_status", "user_id", "author_account_id", "status"),
        Index("ix_channel_identities_sender_status", "sender_account_id", "status"),
        Index(
            "uq_channel_identities_current_pair",
            "user_id",
            "sender_account_id",
            "author_account_id",
            "platform",
            unique=True,
            postgresql_where=text("deleted_at IS NULL AND status != 'replaced'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    sender_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("sender_accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    author_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    replaced_by_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("channel_identities.id", ondelete="RESTRICT"), nullable=True)
    platform: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="active", server_default="active", nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)

    sender_account: Mapped["SenderAccount"] = relationship()
    author_account: Mapped["Account"] = relationship()


class Thread(Base):
    __tablename__ = "threads"
    __table_args__ = (
        Index("ix_threads_user_author_deal", "user_id", "author_account_id", "deal_id"),
        Index("ix_threads_deal_id", "deal_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    channel_identity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("channel_identities.id", ondelete="RESTRICT"), nullable=False, unique=True)
    author_account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False, index=True)
    deal_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("deals.id", ondelete="RESTRICT"), nullable=True)
    is_read_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)

    channel_identity: Mapped["ChannelIdentity"] = relationship()
    author_account: Mapped["Account"] = relationship()


class DealActivity(Base):
    __tablename__ = "deal_activities"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('message', 'stage_changed', 'channel_blocked', 'channel_deleted', 'channel_replaced', 'communication_resumed')",
            name="ck_deal_activities_event_type",
        ),
        Index("ix_deal_activities_deal_created", "deal_id", "created_at", "id"),
        Index("ix_deal_activities_channel_created", "channel_identity_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    deal_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("deals.id", ondelete="RESTRICT"), nullable=False, index=True)
    thread_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("threads.id", ondelete="RESTRICT"), nullable=True)
    channel_identity_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("channel_identities.id", ondelete="RESTRICT"), nullable=True)
    message_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("creator_messages.id", ondelete="RESTRICT"), nullable=True)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    from_stage: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    to_stage: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)


class DealTask(Base):
    __tablename__ = "deal_tasks"
    __table_args__ = (
        Index("ix_deal_tasks_deal_completed", "deal_id", "completed_at"),
        Index(
            "uq_deal_tasks_open_title",
            "deal_id",
            "title",
            unique=True,
            postgresql_where=text("completed_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    deal_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("deals.id", ondelete="RESTRICT"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AdminTelegramSession(Base):
    __tablename__ = "admin_telegram_sessions"
    __table_args__ = (
        CheckConstraint(
            "location IN ('pool', 'contact', 'crawler', 'parser')",
            name="ck_admin_telegram_sessions_location",
        ),
        CheckConstraint(
            "status IN ('available', 'assigned', 'paused', 'maintenance', 'error')",
            name="ck_admin_telegram_sessions_status",
        ),
        Index("ix_admin_telegram_sessions_location_status", "location", "status"),
        Index("ix_admin_telegram_sessions_heartbeat", "last_heartbeat_at"),
        Index(
            "uq_admin_telegram_sessions_storage",
            "location",
            "storage_name",
            unique=True,
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    alias: Mapped[str] = mapped_column(String(100), nullable=False)
    storage_name: Mapped[str] = mapped_column(String(255), nullable=False)
    phone_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    phone_nonce: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    phone_prefix: Mapped[str | None] = mapped_column(String(8), nullable=True)
    phone_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    phone_fingerprint: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    session_fingerprint: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    proxy_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    proxy_nonce: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    proxy_display: Mapped[str | None] = mapped_column(String(255), nullable=True)
    location: Mapped[str] = mapped_column(String(30), default="pool", server_default="pool", nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="available", server_default="available", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    restart_required: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    processed_total: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0", nullable=False)
    validations_total: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)
    updated_by: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class AdminTelegramSessionOperation(Base):
    __tablename__ = "admin_telegram_session_operations"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    idempotency_key: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    session_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("admin_telegram_sessions.id", ondelete="RESTRICT"), nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(30), nullable=False)
    destination: Mapped[str | None] = mapped_column(String(30), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="running", server_default="running", nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class AdminTelegramProxy(Base):
    __tablename__ = "admin_telegram_proxies"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    url_ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    url_nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display: Mapped[str] = mapped_column(String(255), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    last_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), server_default=func.now(), nullable=False)


AdminTelegramSession.telegram_proxy_id: Mapped[int | None] = mapped_column(
    BigInteger,
    ForeignKey("admin_telegram_proxies.id", ondelete="SET NULL"),
    nullable=True,
    unique=True,
)
AdminTelegramSession.auth_status: Mapped[str] = mapped_column(String(30), default="ok", server_default="ok", nullable=False)
AdminTelegramSession.auth_phone_code_hash_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
AdminTelegramSession.auth_phone_code_hash_nonce: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
AdminTelegramSession.auth_code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
AdminTelegramSession.auth_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
AdminTelegramSession.last_auth_error: Mapped[str | None] = mapped_column(String(100), nullable=True)
