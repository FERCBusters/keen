"""Comments: one kind of discussion thread for every record.

Questions were threads on evidence events, risks, PESTLE(E) items, SWOT items,
legal register items and stories; stories and policy documents also kept
comments of their own. Comment threads replace all three. A thread names its
record by type and id, so evidence events, risks, PESTLE(E) items, stories and
each ISMS record with a page of its own take them alike, and the record's
table carries a trigger that removes its threads when the record is deleted.

Question threads, their posts and attachments carry over with their ids. A
thread no longer has a status: each person instead reads threads up to a
time, kept per thread in comment_reads and for every thread at once in
users.comments_seen_before. Everything that exists is read for everyone, except
replies an author had not yet seen and threads that were still unanswered or
under review, which stay unread for the people they now notify. Story and
document comments, and threads whose record no longer exists, are dropped.

question.create and question.delete become comment.create and comment.delete,
keeping their grants, and the questions feature switch becomes comments.
Attachments stored for questions become comment attachments.

Revision ID: 0068_comments
Revises: 0067_meeting_link_once
"""

import sqlalchemy as sa
from alembic import op

revision = "0068_comments"
down_revision = "0067_meeting_link_once"
branch_labels = None
depends_on = None

# Each record type that takes comments, and its table.
TARGET_TABLES = (
    ("event", "events"),
    ("risk", "risks"),
    ("pestle_item", "pestle_items"),
    ("story", "stories"),
    ("isms_document", "isms_documents"),
    ("isms_objective", "isms_objectives"),
    ("isms_asset", "risk_assets"),
    ("isms_person", "isms_people"),
    ("isms_vendor", "isms_vendors"),
    ("isms_swot", "isms_swot"),
    ("isms_legal_item", "isms_legal_items"),
    ("isms_effectiveness_measure", "isms_effectiveness_measures"),
    ("isms_effectiveness_metric", "isms_effectiveness_metric_entries"),
    ("isms_meeting", "isms_meetings"),
)
TRIGGER = "comment_threads_cleanup"
FUNCTION = "keen_delete_record_comments"

# Old code, new code, new description, old description.
PERMISSIONS = (
    (
        "question.create",
        "comment.create",
        "Start comment threads on the records you can read.",
        "Create question threads on supported entities",
    ),
    (
        "question.delete",
        "comment.delete",
        "Delete comment threads, with their replies and attachments.",
        "Delete question threads",
    ),
)
# The starting groups' descriptions, while they are still the ones migrations
# 0049 and 0050 gave them.
GROUP_DESCRIPTIONS = (
    (
        "Internal auditors",
        "Manage the ISMS, risks and PESTLE(E); read evidence; raise and delete "
        "incidents and questions; manage every audit, story and quiz. No "
        "administrator rights.",
        "Manage the ISMS, risks and PESTLE(E); read evidence; raise and delete "
        "incidents and comments; manage every audit, story and quiz. No "
        "administrator rights.",
    ),
    (
        "External auditors",
        "Create and run their own audits; read evidence, ISMS records, risks, "
        "PESTLE(E), stories and anonymised quiz results; ask questions and comment "
        "on stories. Change no record.",
        "Create and run their own audits; read evidence, ISMS records, risks, "
        "PESTLE(E), stories and anonymised quiz results; comment on the records "
        "they read. Change no record.",
    ),
)
# A time before every post, for the threads that stay unread.
UNREAD = "1970-01-01 00:00:00"


def _rename_permissions(bind, *, forward: bool) -> None:
    for old, new, new_description, old_description in PERMISSIONS:
        source, target, description = (
            (old, new, new_description) if forward else (new, old, old_description)
        )
        params = {"source": source, "target": target, "d": description}
        # Holders directly or through a group refresh their permission snapshot.
        bind.execute(
            sa.text("""
            UPDATE users SET authz_version = authz_version + 1
            WHERE id IN (
                SELECT up.user_id FROM user_permissions up
                JOIN permissions p ON p.id = up.permission_id
                WHERE p.code = :source
                UNION
                SELECT ug.user_id FROM user_groups ug
                JOIN group_permissions gp ON gp.group_id = ug.group_id
                JOIN permissions p ON p.id = gp.permission_id
                WHERE p.code = :source
            )
        """),
            params,
        )
        existing = bind.execute(
            sa.text("SELECT id FROM permissions WHERE code = :target"), params
        ).scalar()
        if existing is None:
            bind.execute(
                sa.text(
                    "UPDATE permissions SET code = :target, description = :d "
                    "WHERE code = :source"
                ),
                params,
            )
            continue
        # The installation already has the new code: its grants join it.
        for table, owner in (
            ("user_permissions", "user_id"),
            ("group_permissions", "group_id"),
        ):
            bind.execute(
                sa.text(f"""
                INSERT INTO {table} ({owner}, permission_id)
                SELECT g.{owner}, :target_id FROM {table} g
                JOIN permissions p ON p.id = g.permission_id
                WHERE p.code = :source
                ON CONFLICT DO NOTHING
            """),
                {**params, "target_id": existing},
            )
            bind.execute(
                sa.text(
                    f"DELETE FROM {table} WHERE permission_id IN "
                    "(SELECT id FROM permissions WHERE code = :source)"
                ),
                params,
            )
        bind.execute(sa.text("DELETE FROM permissions WHERE code = :source"), params)


def _describe_groups(bind, *, forward: bool) -> None:
    for name, before, after in GROUP_DESCRIPTIONS:
        old, new = (before, after) if forward else (after, before)
        bind.execute(
            sa.text(
                "UPDATE groups SET description = :new "
                "WHERE name = :name AND description = :old"
            ),
            {"name": name, "old": old, "new": new},
        )


def _rename_feature(bind, old: str, new: str) -> None:
    for table in ("managed_configurations", "managed_configuration_revisions"):
        bind.execute(
            sa.text(f"""
            UPDATE {table}
            SET document = (document - :old) || jsonb_build_object(:new, document -> :old)
            WHERE name = 'features' AND document ? :old
        """),
            {"old": old, "new": new},
        )


def _triggers() -> None:
    op.execute(f"""
        CREATE FUNCTION {FUNCTION}() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            DELETE FROM comment_threads t
            USING old_rows o
            WHERE t.target_type = TG_ARGV[0] AND t.target_id = o.id;
            RETURN NULL;
        END;
        $$
    """)
    for kind, table in TARGET_TABLES:
        op.execute(f"""
            CREATE TRIGGER {TRIGGER} AFTER DELETE ON {table}
            REFERENCING OLD TABLE AS old_rows
            FOR EACH STATEMENT EXECUTE FUNCTION {FUNCTION}('{kind}')
        """)


def upgrade():
    bind = op.get_bind()
    op.add_column(
        "users", sa.Column("comments_seen_before", sa.DateTime(), nullable=True)
    )
    op.execute("""
        CREATE TABLE comment_threads (
            id uuid PRIMARY KEY,
            target_type varchar(32) NOT NULL,
            target_id uuid NOT NULL,
            target_ref varchar(128),
            target_title varchar(512),
            created_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamp NOT NULL,
            updated_at timestamp NOT NULL
        )
    """)
    op.create_index(
        "ix_comment_threads_target", "comment_threads", ["target_type", "target_id"]
    )
    op.create_index(
        "ix_comment_threads_created_by_user_id",
        "comment_threads",
        ["created_by_user_id"],
    )
    op.create_index("ix_comment_threads_updated_at", "comment_threads", ["updated_at"])
    op.execute("""
        CREATE TABLE comment_posts (
            id uuid PRIMARY KEY,
            thread_id uuid NOT NULL REFERENCES comment_threads(id) ON DELETE CASCADE,
            author_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            body text NOT NULL,
            created_at timestamp NOT NULL
        )
    """)
    op.create_index("ix_comment_posts_thread_id", "comment_posts", ["thread_id"])
    op.create_index(
        "ix_comment_posts_author_user_id", "comment_posts", ["author_user_id"]
    )
    op.execute("""
        CREATE TABLE comment_post_attachments (
            id uuid PRIMARY KEY,
            post_id uuid NOT NULL REFERENCES comment_posts(id) ON DELETE CASCADE,
            artifact_id uuid NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
            created_at timestamp NOT NULL
        )
    """)
    op.create_index(
        "ix_comment_post_attachments_post_id", "comment_post_attachments", ["post_id"]
    )
    op.create_index(
        "ix_comment_post_attachments_artifact_id",
        "comment_post_attachments",
        ["artifact_id"],
    )
    op.execute("""
        CREATE TABLE comment_reads (
            thread_id uuid NOT NULL REFERENCES comment_threads(id) ON DELETE CASCADE,
            user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            seen_at timestamp NOT NULL,
            PRIMARY KEY (thread_id, user_id)
        )
    """)
    op.create_index("ix_comment_reads_user_id", "comment_reads", ["user_id"])

    # Threads whose record is gone stay behind.
    known = " UNION ALL ".join(
        f"SELECT '{kind}' AS kind, id FROM {table}" for kind, table in TARGET_TABLES
    )
    op.execute(f"""
        INSERT INTO comment_threads (
            id, target_type, target_id, target_ref, target_title,
            created_by_user_id, created_at, updated_at
        )
        SELECT q.id, r.kind, r.id, q.target_ref, q.target_title,
               q.created_by_user_id, q.created_at,
               COALESCE(
                   (SELECT max(p.created_at) FROM event_question_posts p
                    WHERE p.thread_id = q.id),
                   q.created_at
               )
        FROM event_question_threads q
        JOIN ({known}) r
          ON r.kind = q.target_type AND r.id = COALESCE(q.target_id, q.event_id)
    """)
    op.execute("""
        INSERT INTO comment_posts (id, thread_id, author_user_id, body, created_at)
        SELECT p.id, p.thread_id, p.author_user_id, p.body, p.created_at
        FROM event_question_posts p
        JOIN comment_threads t ON t.id = p.thread_id
    """)
    op.execute("""
        INSERT INTO comment_post_attachments (id, post_id, artifact_id, created_at)
        SELECT a.id, a.post_id, a.artifact_id, a.created_at
        FROM event_question_post_attachments a
        JOIN comment_posts p ON p.id = a.post_id
    """)
    op.execute(
        "UPDATE artifacts SET kind = 'comment_attachment' "
        "WHERE kind = 'question_attachment'"
    )

    # Everything is read as of now, except what was waiting for someone.
    op.execute("UPDATE users SET comments_seen_before = (now() AT TIME ZONE 'utc')")
    op.execute(f"""
        INSERT INTO comment_reads (thread_id, user_id, seen_at)
        SELECT q.id, u.id,
               CASE WHEN u.id = q.created_by_user_id
                    THEN COALESCE(q.author_last_seen_at, q.created_at)
                    ELSE timestamp '{UNREAD}' END
        FROM event_question_threads q
        JOIN comment_threads t ON t.id = q.id
        JOIN users u ON u.is_active
        WHERE q.status IN ('unanswered', 'reviewing')
    """)
    op.execute("""
        INSERT INTO comment_reads (thread_id, user_id, seen_at)
        SELECT q.id, q.created_by_user_id, COALESCE(q.author_last_seen_at, q.created_at)
        FROM event_question_threads q
        JOIN comment_threads t ON t.id = q.id
        WHERE q.status NOT IN ('unanswered', 'reviewing')
          AND q.created_by_user_id IS NOT NULL
          AND q.last_admin_reply_at IS NOT NULL
          AND (q.author_last_seen_at IS NULL
               OR q.author_last_seen_at < q.last_admin_reply_at)
    """)

    op.drop_table("event_question_post_attachments")
    op.drop_table("event_question_posts")
    op.drop_table("event_question_threads")
    op.drop_table("story_comments")
    op.drop_table("isms_document_comments")
    _triggers()

    _rename_permissions(bind, forward=True)
    _describe_groups(bind, forward=True)
    _rename_feature(bind, "questions", "comments")


def downgrade():
    bind = op.get_bind()
    _rename_feature(bind, "comments", "questions")
    _describe_groups(bind, forward=False)
    _rename_permissions(bind, forward=False)
    for _, table in TARGET_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON {table}")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}()")

    op.execute("""
        CREATE TABLE isms_document_comments (
            id uuid PRIMARY KEY,
            document_id uuid NOT NULL REFERENCES isms_documents(id) ON DELETE CASCADE,
            body text NOT NULL,
            author_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamp NOT NULL
        )
    """)
    op.create_index(
        "ix_isms_document_comments_document_id",
        "isms_document_comments",
        ["document_id"],
    )
    op.execute("""
        CREATE TABLE story_comments (
            id uuid PRIMARY KEY,
            story_id uuid NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
            body text NOT NULL,
            created_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamp NOT NULL
        )
    """)
    op.create_index(
        "ix_story_comments_story_created", "story_comments", ["story_id", "created_at"]
    )
    op.execute("""
        CREATE TABLE event_question_threads (
            id uuid PRIMARY KEY,
            event_id uuid REFERENCES events(id) ON DELETE CASCADE,
            created_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            status varchar(32) DEFAULT 'unanswered' NOT NULL,
            created_at timestamp NOT NULL,
            updated_at timestamp NOT NULL,
            last_admin_reply_at timestamp,
            author_last_seen_at timestamp,
            target_type varchar(32) NOT NULL,
            target_id uuid,
            target_ref varchar(128),
            target_title varchar(512),
            CONSTRAINT ck_event_question_thread_status
                CHECK (status IN ('unanswered', 'reviewing', 'answered'))
        )
    """)
    for column in (
        "author_last_seen_at",
        "created_by_user_id",
        "event_id",
        "last_admin_reply_at",
        "status",
        "target_type",
        "updated_at",
    ):
        op.create_index(
            f"ix_event_question_threads_{column}", "event_question_threads", [column]
        )
    op.create_index(
        "ix_event_question_threads_target",
        "event_question_threads",
        ["target_type", "target_id"],
    )
    op.execute("""
        CREATE TABLE event_question_posts (
            id uuid PRIMARY KEY,
            thread_id uuid NOT NULL
                REFERENCES event_question_threads(id) ON DELETE CASCADE,
            author_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
            body text NOT NULL,
            created_at timestamp NOT NULL
        )
    """)
    op.create_index(
        "ix_event_question_posts_thread_id", "event_question_posts", ["thread_id"]
    )
    op.create_index(
        "ix_event_question_posts_created_at", "event_question_posts", ["created_at"]
    )
    op.execute("""
        CREATE TABLE event_question_post_attachments (
            id uuid PRIMARY KEY,
            post_id uuid NOT NULL
                REFERENCES event_question_posts(id) ON DELETE CASCADE,
            artifact_id uuid NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
            created_at timestamp NOT NULL
        )
    """)
    op.create_index(
        "ix_event_question_post_attachments_post_id",
        "event_question_post_attachments",
        ["post_id"],
    )
    op.create_index(
        "ix_question_attachments_artifact",
        "event_question_post_attachments",
        ["artifact_id"],
    )
    # Questions were on these records only; every thread comes back answered.
    op.execute("""
        INSERT INTO event_question_threads (
            id, event_id, created_by_user_id, status, created_at, updated_at,
            target_type, target_id, target_ref, target_title
        )
        SELECT id, CASE WHEN target_type = 'event' THEN target_id END,
               created_by_user_id, 'answered', created_at, updated_at,
               target_type, target_id, target_ref, target_title
        FROM comment_threads
        WHERE target_type IN (
            'event', 'risk', 'pestle_item', 'isms_swot', 'isms_legal_item', 'story'
        )
    """)
    op.execute("""
        INSERT INTO event_question_posts (id, thread_id, author_user_id, body, created_at)
        SELECT p.id, p.thread_id, p.author_user_id, p.body, p.created_at
        FROM comment_posts p
        JOIN event_question_threads t ON t.id = p.thread_id
    """)
    op.execute("""
        INSERT INTO event_question_post_attachments (id, post_id, artifact_id, created_at)
        SELECT a.id, a.post_id, a.artifact_id, a.created_at
        FROM comment_post_attachments a
        JOIN event_question_posts p ON p.id = a.post_id
    """)
    op.execute(
        "UPDATE artifacts SET kind = 'question_attachment' "
        "WHERE kind = 'comment_attachment'"
    )
    op.drop_table("comment_reads")
    op.drop_table("comment_post_attachments")
    op.drop_table("comment_posts")
    op.drop_table("comment_threads")
    op.drop_column("users", "comments_seen_before")
