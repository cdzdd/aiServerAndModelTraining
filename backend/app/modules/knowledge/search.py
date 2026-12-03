"""Literal, permission-scoped keyword search over published knowledge."""

import re
from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import exists, func, literal, or_, select, union_all
from sqlalchemy.orm import Session

from app.core.security import AuthError
from app.modules.auth.models import User
from app.modules.auth.schemas import Actor
from app.modules.ingestion.models import Chunk, Document, DocumentRevision
from app.modules.knowledge.models import FAQ, KnowledgeBase
from app.modules.knowledge.permissions import visible_condition


class SearchHit(BaseModel):
    id: UUID
    kind: Literal["knowledge_base", "faq", "document"]
    kb_id: UUID
    kb_name: str
    title: str
    snippet: str


class SearchPage(BaseModel):
    items: list[SearchHit]
    total: int
    page: int
    page_size: int


def _excerpt(text: str, words: list[str]) -> str:
    text = " ".join(text.split())
    match = re.search("|".join(re.escape(word) for word in words), text, re.IGNORECASE)
    start = max(0, match.start() - 36) if match else 0
    end = start + 160
    return ("…" if start else "") + text[start:end] + ("…" if len(text) > end else "")


def _matches(word, *columns):
    return or_(*(column.icontains(word, autoescape=True) for column in columns))


def search(db: Session, actor: Actor, q: str, page: int, page_size: int) -> dict:
    words = q.split()
    if not words or len(words) > 8 or "\x00" in q:
        raise AuthError(422, "VALIDATION_ERROR", "请输入 1 至 8 个搜索关键词。")

    # Check visibility and current actor role in the same statement that reads content.
    current_actor = exists(
        select(1).where(User.id == actor.user_id, User.is_active.is_(True), User.role == actor.role)
    )
    visible = (
        select(KnowledgeBase)
        .where(visible_condition(actor), current_actor)
        .cte("visible_knowledge")
    )

    def hit(kind, source_id, title, body):
        return select(
            source_id.label("id"),
            literal(kind).label("kind"),
            visible.c.id.label("kb_id"),
            visible.c.name.label("kb_name"),
            title.label("title"),
            body.label("body"),
        ).select_from(visible)

    library_hits = hit("knowledge_base", visible.c.id, visible.c.name, visible.c.description).where(
        *(_matches(word, visible.c.name, visible.c.description) for word in words)
    )
    faq_hits = (
        hit("faq", FAQ.id, FAQ.question, FAQ.answer)
        .join(FAQ, FAQ.kb_id == visible.c.id)
        .where(
            FAQ.is_active.is_(True),
            FAQ.indexed_version == FAQ.version,
            *(_matches(word, FAQ.question, FAQ.answer) for word in words),
        )
    )

    indexed = (
        select(Chunk.text)
        .where(
            Chunk.document_id == Document.id,
            Chunk.kb_id == Document.kb_id,
            Chunk.revision_id == Document.active_revision_id,
            Chunk.embedding.is_not(None),
        )
        .correlate(Document)
    )
    preview = (
        indexed.order_by(
            or_(*(_matches(word, Chunk.text) for word in words)).desc(),
            Chunk.chunk_index,
            Chunk.id,
        )
        .limit(1)
        .scalar_subquery()
    )
    document_hits = (
        hit("document", Document.id, DocumentRevision.filename, preview)
        .join(Document, Document.kb_id == visible.c.id)
        .join(
            DocumentRevision,
            (DocumentRevision.id == Document.active_revision_id)
            & (DocumentRevision.document_id == Document.id),
        )
        .where(
            Document.status.not_in(("disabled", "deleted")),
            indexed.exists(),
            *(
                or_(
                    _matches(word, DocumentRevision.filename),
                    indexed.where(_matches(word, Chunk.text)).exists(),
                )
                for word in words
            ),
        )
    )
    hits = union_all(library_hits, faq_hits, document_hits).subquery()
    total = db.scalar(select(func.count()).select_from(hits))
    rows = db.execute(
        select(hits)
        .order_by(hits.c.kb_name, hits.c.kind, hits.c.title, hits.c.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).mappings()
    items = [SearchHit(**row, snippet=_excerpt(row["body"] or "", words)) for row in rows]
    return {"items": items, "total": total, "page": page, "page_size": page_size}
