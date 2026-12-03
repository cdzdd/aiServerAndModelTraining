from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, update

from app.modules.ingestion.models import Chunk, Document, DocumentRevision
from app.modules.knowledge.models import FAQ, KnowledgeBase

from .conftest import create_faq, create_kb, members

PATH = "/api/v1/knowledge-search"


def search(client, q, **params):
    response = client.get(PATH, params={"q": q, **params})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def document(db, kb, filename, revisions, *, active=None, status="ready"):
    document_id = uuid4()
    kb_id = UUID(kb["id"])
    ids = [uuid4() for _ in revisions]
    db.execute(
        insert(Document),
        {
            "id": document_id,
            "kb_id": kb_id,
            "filename": filename,
            "status": status,
            "active_revision_id": ids[active] if active is not None else None,
        },
    )
    for revision_id, (revision_name, body, embedded) in zip(ids, revisions, strict=True):
        db.execute(
            insert(DocumentRevision),
            {
                "id": revision_id,
                "document_id": document_id,
                "filename": revision_name,
                "content_sha256": revision_id.hex * 2,
                "storage_key": str(revision_id),
                "file_type": "md",
            },
        )
        for index, text in enumerate(body):
            db.execute(
                insert(Chunk),
                {
                    "kb_id": kb_id,
                    "document_id": document_id,
                    "revision_id": revision_id,
                    "chunk_index": index,
                    "title": revision_name,
                    "text": text,
                    "embedding": ([1.0] + [0.0] * 511) if embedded else None,
                    "embedding_model": "search-fixture" if embedded else None,
                    "embedding_version": "1" if embedded else None,
                },
            )
    return str(document_id)


def test_searches_partial_words_and_indexed_document_body(client, admin, reader, migrated_engine):
    other, _ = reader
    kb = create_kb(
        client, name="青竹检索资料", description="场地设备与集成指引", visibility="public"
    )
    faq = create_faq(
        client, kb, question="青竹 HDMI 报警是什么意思？", answer="检查输入源，再重新连接设备。"
    )
    with migrated_engine.begin() as db:
        db.execute(update(FAQ).where(FAQ.id == UUID(faq["id"])).values(indexed_version=1))
        selected = document(
            db,
            kb,
            "青竹说明书-草稿.md",
            [
                ("青竹说明书-草稿.md", ["失效识别字不应出现。"], True),
                ("青竹说明书.md", ["试点指引。" * 50 + "确保独立供电。", "端口核对 HDMI。"], True),
            ],
            active=1,
            status="processing",
        )

    (kb_hit,) = search(other, "青竹 集成")["items"]
    assert (kb_hit["kind"], kb_hit["kb_id"], kb_hit["title"]) == (
        "knowledge_base",
        kb["id"],
        kb["name"],
    )
    (faq_hit,) = search(other, "hdmi 输入源")["items"]
    assert (faq_hit["kind"], faq_hit["id"], faq_hit["kb_name"]) == ("faq", faq["id"], kb["name"])
    assert "输入源" in faq_hit["snippet"]
    (doc_hit,) = search(other, "说明书 独立供电 hdmi")["items"]
    assert (doc_hit["kind"], doc_hit["id"], doc_hit["title"]) == (
        "document",
        selected,
        "青竹说明书.md",
    )
    assert "独立供电" in doc_hit["snippet"] or "HDMI" in doc_hit["snippet"]
    assert len(doc_hit["snippet"]) <= 162
    assert search(other, "失效识别字")["total"] == 0
    assert search(other, "青竹说明书-草稿")["total"] == 0
    assert search(other, "青竹", page_size=1)["total"] == 3
    assert search(other, "青竹", page_size=1, page=4)["items"] == []


def test_search_rechecks_scope_and_hides_unindexed_sources(client, admin, reader, migrated_engine):
    other, person = reader
    granted = create_kb(client, name="紫藤授权命中", visibility="restricted")
    denied = create_kb(client, name="紫藤隐藏命中", visibility="restricted")
    disabled = create_kb(client, name="紫藤停用命中", visibility="public")
    assert members(client, granted, [person["id"]]).status_code == 200
    ready = create_faq(client, granted, question="紫藤授权结果")
    secret = create_faq(client, denied, question="紫藤隐藏答案")
    pending = create_faq(client, granted, question="紫藤尚未发布")
    with migrated_engine.begin() as db:
        db.execute(
            update(KnowledgeBase)
            .where(KnowledgeBase.id == UUID(disabled["id"]))
            .values(is_active=False)
        )
        db.execute(
            update(FAQ)
            .where(FAQ.id.in_([UUID(ready["id"]), UUID(secret["id"])]))
            .values(indexed_version=1)
        )
        db.execute(
            update(FAQ).where(FAQ.id == UUID(pending["id"])).values(version=2, indexed_version=1)
        )
        visible_doc = document(
            db,
            granted,
            "紫藤公开给成员.md",
            [("紫藤公开给成员.md", ["仅成员可查的紫藤文档。"], True)],
            active=0,
        )
        document(
            db, denied, "紫藤隐藏文档.md", [("紫藤隐藏文档.md", ["隐藏紫藤。"], True)], active=0
        )
        document(
            db, granted, "紫藤待解析.md", [("紫藤待解析.md", ["紫藤。"], False)], status="parsed"
        )
        document(db, granted, "紫藤无索引.md", [("紫藤无索引.md", ["紫藤。"], False)], active=0)
        document(
            db,
            granted,
            "紫藤已停用.md",
            [("紫藤已停用.md", ["紫藤。"], True)],
            active=0,
            status="disabled",
        )

    assert {item["id"] for item in search(other, "紫藤")["items"]} == {
        granted["id"],
        ready["id"],
        visible_doc,
    }
    assert members(client, {**granted, "version": 2}, []).status_code == 200
    assert search(other, "紫藤")["total"] == 0
    assert disabled["id"] not in {item["kb_id"] for item in search(client, "紫藤")["items"]}


@pytest.mark.parametrize("q", [" ", "\x00", "a " * 9, "a" * 81])
def test_invalid_search_requests_are_rejected(client, admin, q):
    assert client.get(PATH, params={"q": q}).status_code == 422


def test_search_is_authenticated_and_treats_wildcards_as_literal(client, admin, auth_app):
    with TestClient(auth_app) as anonymous:
        assert anonymous.get(PATH, params={"q": "a"}).status_code == 401
    selected = create_kb(client, name="食堂进度94%_甲", visibility="public")
    create_kb(client, name="食堂进度94A_甲", visibility="public")
    (hit,) = search(client, "94%_甲")["items"]
    assert hit["id"] == selected["id"]
