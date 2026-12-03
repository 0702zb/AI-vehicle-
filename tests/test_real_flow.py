from concept_platform.real_flow import LocalDocRAG


def test_local_doc_rag_is_scoped_to_the_frozen_session() -> None:
    rag = LocalDocRAG("sha256:session", "web-project")
    hits = rag.retrieve("轴距 电池包 热管理 区域控制器")
    assert hits
    assert all(hit.project_id == "web-project" for hit in hits)
    assert all(hit.context_manifest_hash == "sha256:session" for hit in hits)
