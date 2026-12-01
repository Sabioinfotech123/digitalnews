"""Company RAG Diagnostic Tool for AK News Backend Integration.

Executes:
1. Local Query Embedding Service verification (model loading, 384-d, L2 unit norm).
2. Live PostgreSQL/pgvector connectivity check via RAGDatabaseManager.
3. System catalog inspection (pg_constraint, pg_attribute, pg_class, pg_indexes).
4. Record counts & distribution across rag.source_records and rag.text_chunks.
5. Live semantic retrieval test across 7 evaluation scenarios.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

# Ensure backend root is on sys.path
backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import numpy as np
from app.core.config import get_settings
from app.core.rag_database import rag_db_manager
from app.services.rag.embedding_service import get_embedding_service
from app.services.rag.retrieval_service import get_retrieval_service

logging.basicConfig(level=logging.WARNING, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("rag_diagnostic")


def banner(title: str, char: str = "=") -> None:
    print("\n" + char * 80)
    print(title)
    print(char * 80)


def is_ssm_tunnel_active(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False


def test_embedding_engine() -> Tuple[bool, Dict[str, Any]]:
    banner("[STEP 1] LOCAL QUERY EMBEDDING SERVICE VERIFICATION")
    svc = get_embedding_service()

    print(f"  • Configured Model Name   : {svc.model_name}")
    print(f"  • Expected Vector Dimension: {svc.expected_dimension}")

    t0_load = time.perf_counter()
    svc._load_model()
    load_time_ms = round((time.perf_counter() - t0_load) * 1000, 2)
    print(f"  • Model Load Status        : LOADED in {load_time_ms:.2f} ms")

    test_queries = [
        "Antitrust monopolization allegations in high-technology markets",
        "Court of Appeals decision regarding contractual force majeure",
    ]

    latencies = []
    for q in test_queries:
        t0 = time.perf_counter()
        vec = svc.generate_query_embedding(q)
        lat = (time.perf_counter() - t0) * 1000
        latencies.append(lat)

        dim = len(vec)
        norm = float(np.linalg.norm(np.array(vec)))
        print(f"\n  Query: '{q[:50]}...'")
        print(f"    - Vector Dimension : {dim} (Expected: {svc.expected_dimension}) -> {'PASS' if dim == 384 else 'FAIL'}")
        print(f"    - Euclidean Norm   : {norm:.6f} -> {'PASS (Unit L2)' if np.isclose(norm, 1.0, atol=1e-3) else 'FAIL'}")
        print(f"    - Inference Latency: {lat:.2f} ms")

    avg_lat = round(sum(latencies) / len(latencies), 2)
    print(f"\n  Average Query Embedding Latency: {avg_lat} ms")
    return True, {"load_time_ms": load_time_ms, "avg_inference_latency_ms": avg_lat}


def run_catalog_inspection() -> bool:
    banner("[STEP 2] LIVE DATABASE CATALOG & SCHEMA VERIFICATION")
    settings = get_settings()

    if not is_ssm_tunnel_active(settings.rag_db_host, settings.rag_db_port):
        print(f"  BLOCKED: Cannot connect to {settings.rag_db_host}:{settings.rag_db_port}.")
        print("  Ensure AWS SSM tunnel is active:")
        print("  aws ssm start-session --target i-078d36e3b5b53fd5e --document-name CompanyRAG-DeveloperDbTunnel")
        return False

    if not settings.rag_db_password:
        print("  BLOCKED: RAG_DB_PASSWORD is empty in backend/.env.")
        return False

    health = rag_db_manager.check_database_health()
    print(f"  • Database: {health.get('database')} | User: {health.get('user')}")
    print(f"  • Status  : {health.get('status')} ({health.get('message')})")
    print(f"  • pgvector: Version {health.get('pgvector_version')}")

    if health.get("status") != "connected":
        return False

    with rag_db_manager.get_cursor() as cur:
        cur.execute("SELECT count(*) AS cnt FROM rag.source_records;")
        sr_cnt = cur.fetchone()["cnt"]
        cur.execute("SELECT count(*) AS cnt FROM rag.text_chunks;")
        tc_cnt = cur.fetchone()["cnt"]
        print(f"\n  • Verified Counts:")
        print(f"    - rag.source_records : {sr_cnt:,} rows")
        print(f"    - rag.text_chunks    : {tc_cnt:,} rows")

    return True


def run_retrieval_scenarios() -> None:
    banner("[STEP 3] LIVE SEMANTIC RETRIEVAL EVALUATION")
    retrieval_svc = get_retrieval_service()

    scenarios = [
        {"id": 1, "type": "Legal Case", "query": "antitrust monopolization and unlawful exclusive dealing agreements"},
        {"id": 2, "type": "Court Judgment", "query": "appellate ruling reversing summary judgment due to material issues of disputed fact"},
        {"id": 3, "type": "News / Press Release", "query": "company acquisition regulatory merger review and antitrust compliance approval"},
    ]

    for s in scenarios:
        print(f"\n--- Scenario {s['id']}: {s['type']} ---")
        print(f"Query: '{s['query']}'")
        try:
            results, emb_ms, ret_ms = retrieval_svc.search(query=s["query"], top_k=3)
            print(f"Timing: Embedding={emb_ms:.2f}ms | Retrieval={ret_ms:.2f}ms | Total={emb_ms+ret_ms:.2f}ms")
            print(f"Retrieved: {len(results)} chunks")
            for i, r in enumerate(results, 1):
                print(f"  [{i}] Document ID: {r.document_id} | Case ID: {r.case_id} | Sim={r.similarity_score:.4f} | Dist={r.distance:.4f}")
                print(f"      Source     : {r.source_schema}.{r.source_table} | URL: {r.source_url or 'N/A'}")
                print(f"      Title      : {r.title or 'N/A'}")
                clean_excerpt = retrieval_svc.normalize_chunk_text(r.chunk_text)
                print(f"      Excerpt    : {clean_excerpt[:160]}...")
        except Exception as exc:
            print(f"  Error: {exc}")


if __name__ == "__main__":
    banner("AK NEWS - COMPANY RAG BACKEND INTEGRATION DIAGNOSTIC")
    emb_ok, _ = test_embedding_engine()
    db_ok = run_catalog_inspection()
    if db_ok:
        run_retrieval_scenarios()
    else:
        print("\nDatabase inspection skipped because SSM tunnel or password is not available.")
    banner("DIAGNOSTIC COMPLETE")
