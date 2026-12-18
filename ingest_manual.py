# ingest_manual.py
import os
import re
import sys
import hashlib
import time
from typing import List, Dict, Any

from docx import Document
from docx.oxml.text.paragraph import CT_P
from docx.oxml.table import CT_Tbl
from docx.table import Table
from docx.text.paragraph import Paragraph
from sqlalchemy import text

from app.database import engine
try:
    from embedding_service import get_embedding_vector
except ImportError:
    from app.embedding_service import get_embedding_vector

DOCX_PATH = sys.argv[1] if len(sys.argv) > 1 else "KMP_CSDMS_Master_Technical_Manual_v7_Redacted.docx"
MAX_CHUNK_CHARS = 2600  # ~650 tokens per chunk


def infer_module_key(title: str, body: str) -> str:
    blob = f"{title} {body[:300]}".lower()
    if "999" in blob or "eru" in blob:
        return "eru_999"
    if "charge office" in blob or "handover" in blob or "desk verification" in blob:
        return "charge_office_handover"
    if "lock-up" in blob or "lockup" in blob or "cell census" in blob:
        return "lockup-matrix"
    if "crime" in blob or "statement" in blob or "dossier" in blob:
        return "reports"
    if "nominal roll" in blob or "hr & establishments" in blob or "manpower summary" in blob:
        return "nominal-roll"
    if "command master ledger" in blob or "consolidated" in blob:
        return "consolidated"
    if "communications" in blob or "direct messaging" in blob:
        return "Admin_Communication"
    if "exhibit" in blob or "impounded" in blob:
        return "exhibits"
    if "disruptive ops" in blob or "agricultural" in blob:
        return "statistics"
    if "approvals" in blob or "clearance matrix" in blob or "kill-switch" in blob:
        return "approvals"
    if "analytics" in blob:
        return "analytics"
    if "documents" in blob or "repository" in blob:
        return "documents"
    return "general"


def infer_audience(title: str) -> str:
    t = title.lower()
    if any(k in t for k in ("1.1", "1.5", "1.7", "7.1", "login", "onboarding", "password reset", "signup")):
        return "public_login"
    if any(k in t for k in ("4.4 ", "4.7", "approvals", "kill-switch", "governance", "part v")):
        return "admin_only"
    return "authenticated"


def iter_doc_blocks(doc: Document):
    """Yield Paragraph and Table objects in exact document order."""
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, doc)
        elif isinstance(child, CT_Tbl):
            yield Table(child, doc)


def is_section_heading(text_val: str) -> bool:
    t = text_val.strip()
    if not t or len(t) > 140:
        return False
    return bool(
        re.match(r"^(Part\s+[IVX]+:|Executive Overview|\d+\.\d+[A-Z]?\s+)", t, flags=re.IGNORECASE)
    )


def table_to_text(tbl: Table) -> str:
    rows_out = []
    headers = [c.text.strip().replace("\n", " ") for c in tbl.rows[0].cells] if tbl.rows else []
    # Skip 1-column screenshot cards if they only have title + caption (keep their Navigation Guide text cleanly)
    if len(tbl.columns) == 1 and len(tbl.rows) == 2:
        title = tbl.rows[0].cells[0].text.strip()
        guide = tbl.rows[1].cells[0].text.strip()
        if title and guide:
            return f"Screen Guide — {title}: {guide}"
        return ""

    for r_idx, row in enumerate(tbl.rows):
        cells = [c.text.strip().replace("\n", " ") for c in row.cells]
        if not any(cells):
            continue
        if r_idx == 0:
            continue
        if len(headers) == len(cells):
            paired = " | ".join(f"{h}: {v}" for h, v in zip(headers, cells) if v)
            rows_out.append(f"- {paired}")
        else:
            rows_out.append("- " + " | ".join(cells))
    return "\n".join(rows_out)


def parse_docx_to_chunks(path: str) -> List[Dict[str, Any]]:
    doc = Document(path)
    sections: List[Dict[str, Any]] = []
    current_title = "Executive Overview"
    current_lines: List[str] = []
    approx_page = 1
    char_counter = 0

    def flush_section():
        nonlocal current_lines
        body = "\n".join(l for l in current_lines if l.strip()).strip()
        if not body:
            current_lines = []
            return
        # Split oversized sections into clean sub-chunks
        start = 0
        part_num = 1
        while start < len(body):
            end = min(start + MAX_CHUNK_CHARS, len(body))
            if end < len(body):
                nl = body.rfind("\n", start, end)
                if nl > start + 500:
                    end = nl
            piece = body[start:end].strip()
            if piece:
                title_label = current_title if part_num == 1 else f"{current_title} (Part {part_num})"
                chunk_key = hashlib.md5(f"{title_label}".encode("utf-8")).hexdigest()
                content_hash = hashlib.sha256(f"{title_label}\n{piece}".encode("utf-8")).hexdigest()
                sections.append({
                    "chunk_key": chunk_key,
                    "section_title": title_label[:180],
                    "page_number": approx_page,
                    "module_key": infer_module_key(title_label, piece),
                    "audience": infer_audience(title_label),
                    "content": piece,
                    "content_hash": content_hash,
                })
                part_num += 1
            start = end
        current_lines = []

    for block in iter_doc_blocks(doc):
        if isinstance(block, Paragraph):
            txt = block.text.strip()
            if not txt:
                continue
            char_counter += len(txt)
            approx_page = max(1, (char_counter // 2400) + 1)
            if is_section_heading(txt):
                flush_section()
                current_title = txt
            else:
                current_lines.append(txt)
        elif isinstance(block, Table):
            tbl_txt = table_to_text(block)
            if tbl_txt:
                char_counter += len(tbl_txt)
                approx_page = max(1, (char_counter // 2400) + 1)
                current_lines.append(tbl_txt)

    flush_section()
    return sections


def ensure_table(conn):
    conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector;"))
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS manual_chunks (
            id SERIAL PRIMARY KEY,
            chunk_key TEXT UNIQUE NOT NULL,
            section_title TEXT NOT NULL,
            page_number INTEGER DEFAULT 1,
            module_key TEXT DEFAULT 'general',
            audience TEXT DEFAULT 'authenticated',
            content TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            embedding vector(768),
            updated_at TIMESTAMP DEFAULT NOW()
        );
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_manual_chunks_audience ON manual_chunks (audience);
    """))
    conn.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_manual_chunks_module ON manual_chunks (module_key);
    """))


def main():
    if not os.path.exists(DOCX_PATH):
        print(f"❌ File not found: {DOCX_PATH}")
        sys.exit(1)

    print(f"📄 Parsing {DOCX_PATH}...")
    chunks = parse_docx_to_chunks(DOCX_PATH)
    print(f"✅ Extracted {len(chunks)} structured chunks.")

    inserted = updated = skipped = 0
    active_keys = [c["chunk_key"] for c in chunks]

    with engine.begin() as conn:
        ensure_table(conn)
        existing_rows = conn.execute(text("SELECT chunk_key, content_hash FROM manual_chunks")).fetchall()
        existing_map = {r.chunk_key: r.content_hash for r in existing_rows}

        for i, c in enumerate(chunks, start=1):
            if existing_map.get(c["chunk_key"]) == c["content_hash"]:
                skipped += 1
                continue

            print(f"[{i}/{len(chunks)}] Embedding: {c['section_title']} ({c['module_key']} | {c['audience']})")
            vec = get_embedding_vector(f"{c['section_title']}\n{c['content']}")

            conn.execute(
                text("""
                    INSERT INTO manual_chunks
                        (chunk_key, section_title, page_number, module_key, audience, content, content_hash, embedding, updated_at)
                    VALUES
                        (:chunk_key, :section_title, :page_number, :module_key, :audience, :content, :content_hash, CAST(:embedding AS vector), NOW())
                    ON CONFLICT (chunk_key) DO UPDATE SET
                        section_title = EXCLUDED.section_title,
                        page_number   = EXCLUDED.page_number,
                        module_key    = EXCLUDED.module_key,
                        audience      = EXCLUDED.audience,
                        content       = EXCLUDED.content,
                        content_hash  = EXCLUDED.content_hash,
                        embedding     = EXCLUDED.embedding,
                        updated_at    = NOW();
                """),
                {**c, "embedding": str(vec)},
            )
            if c["chunk_key"] in existing_map:
                updated += 1
            else:
                inserted += 1
            time.sleep(0.15)  # Gentle pacing for Gemini embedding API

        # Clean up any removed sections
        if active_keys:
            conn.execute(
                text("DELETE FROM manual_chunks WHERE NOT (chunk_key = ANY(:keys))"),
                {"keys": active_keys},
            )

    print(f"\n🎉 Done! Inserted: {inserted} | Updated: {updated} | Unchanged (Skipped): {skipped}")


if __name__ == "__main__":
    main()
