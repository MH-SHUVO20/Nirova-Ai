"""
NirovaAI — RAG Knowledge Base Ingestion (CLI)
==============================================
Loads built-in Bangladesh medical guidance PLUS all .pdf, .txt, and .md files
from the `data/` folder into MongoDB `knowledge_chunks`.

Usage:
    # Fast mode (no PyTorch / embeddings required — uses MongoDB text search):
    python scripts/ingest_rag.py --no-embed

    # With multilingual embeddings (requires sentence-transformers installed):
    python scripts/ingest_rag.py

    # Options:
    python scripts/ingest_rag.py --no-embed --data-dir data --reset
    python scripts/ingest_rag.py --no-embed --skip-builtin
    python scripts/ingest_rag.py --no-embed --chunk-size 650 --overlap 100
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

from dotenv import load_dotenv
import httpx
from motor.motor_asyncio import AsyncIOMotorClient

load_dotenv(dotenv_path=REPO_ROOT / ".env")
logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger(__name__)

MONGODB_URI = os.getenv("MONGODB_URI", "")
MONGODB_DB = os.getenv("MONGODB_DB_NAME", "nirovaai")
JINA_API_KEY = os.getenv("JINA_API_KEY", "").strip()
JINA_EMBED_MODEL = os.getenv("JINA_EMBED_MODEL", "jina-embeddings-v3").strip()
JINA_EMBED_DIMENSIONS = int(os.getenv("JINA_EMBED_DIMENSIONS", "512"))
JINA_EMBEDDINGS_URL = "https://api.jina.ai/v1/embeddings"

# Built-in baseline Bangladesh medical knowledge (English + Bangla)
KNOWLEDGE_BASE = [
    {
        "content": (
            "Dengue fever is a mosquito-borne viral infection common in Bangladesh, "
            "especially during monsoon season (June-October). Symptoms include sudden high fever "
            "(103-104°F), severe headache, pain behind the eyes, muscle and joint pain, nausea, "
            "vomiting, and skin rash. Warning signs include severe abdominal pain, persistent "
            "vomiting, bleeding from gums or nose, and rapid breathing. Care: rest, ORS, "
            "paracetamol (avoid aspirin/ibuprofen). NS1 antigen test confirms dengue in first 5 days. "
            "IgG and IgM antibody tests are used in later stages."
        ),
        "source": "WHO Bangladesh Dengue Guidelines",
        "category": "dengue",
    },
    {
        "content": (
            "Typhoid fever is caused by Salmonella typhi, transmitted through contaminated food and water. "
            "Symptoms: sustained fever (103-104°F), weakness, stomach pain, headache, loss of appetite, "
            "constipation or diarrhea. Diagnosis relies on blood culture (preferred) and clinical evaluation. "
            "Prevention: safe drinking water, food hygiene, and typhoid vaccination available in Bangladesh. "
            "Antibiotics must be prescribed by a licensed physician."
        ),
        "source": "WHO Typhoid Guidelines",
        "category": "typhoid",
    },
    {
        "content": (
            "Tuberculosis (TB) remains a major health challenge in Bangladesh. "
            "Symptoms: persistent cough for 3+ weeks, chest pain, coughing up blood, weakness, "
            "weight loss, night sweats, fever. Diagnosis: sputum test, chest X-ray, GeneXpert. "
            "Treatment: 6-month course (DOTS program) available FREE at government health centers across Bangladesh."
        ),
        "source": "IEDCR TB Report Bangladesh",
        "category": "tuberculosis",
    },
    {
        "content": (
            "Arsenicosis in Bangladesh: groundwater arsenic exposure affects millions in districts such as "
            "Comilla, Noakhali, Chandpur, Munshiganj, and Faridpur. Symptoms develop after years: skin lesions "
            "(melanosis, keratosis), numbness, and long-term cancer risk. Prevention: use safe surface water, "
            "tested deep tube wells, or certified arsenic filters, along with a nutritious diet."
        ),
        "source": "WHO Bangladesh Arsenicosis Report",
        "category": "arsenicosis",
    },
    {
        "content": (
            "Malaria in Bangladesh is endemic in the Chittagong Hill Tracts. "
            "Symptoms: fever with chills and sweating (often cyclical), headache, muscle pain, fatigue, nausea, "
            "vomiting. Falciparum malaria can cause cerebral malaria — a medical emergency. "
            "Diagnosis: rapid diagnostic test (RDT) or blood smear. Free treatment is available at government hospitals. "
            "Prevention: insecticide-treated bed nets."
        ),
        "source": "IEDCR Malaria Guidelines Bangladesh",
        "category": "malaria",
    },
    {
        "content": (
            "Paracetamol (common brands: Napa, Ace): for fever and mild pain. "
            "Always follow label or doctor instructions and NEVER exceed the maximum daily dose — overdose causes "
            "severe liver damage. Avoid alcohol when taking paracetamol. For suspected dengue fever, avoid "
            "ibuprofen, diclofenac, and aspirin unless specifically cleared by a doctor."
        ),
        "source": "Bangladesh Drug Reference",
        "category": "medication",
    },
    {
        "content": (
            "ORS (Oral Rehydration Solution) is critical for dehydration in Bangladesh. "
            "Dissolve 1 standard ORS packet in clean water strictly as directed on the packet. "
            "Give small, frequent sips if nauseous or vomiting. Essential for dengue, diarrhea, cholera, "
            "and fever with heavy sweating."
        ),
        "source": "DGHS Bangladesh Hydration Guidelines",
        "category": "treatment",
    },
    {
        "content": (
            "ডেঙ্গু জ্বরের লক্ষণ: হঠাৎ তীব্র জ্বর, মাথাব্যথা, চোখের পেছনে ব্যথা, শরীর ও গিরায় ব্যথা, বমি বমি ভাব, শরীরে র‍্যাশ। "
            "বিপদের লক্ষণ: পেটে তীব্র ব্যথা, ক্রমাগত বমি, রক্তক্ষরণ, শ্বাসকষ্ট। "
            "করণীয়: বিশ্রাম, পর্যাপ্ত পানি ও ORS পান, চিকিৎসকের পরামর্শ অনুযায়ী প্যারাসিটামল। "
            "প্রথম ৫ দিনে NS1 পরীক্ষা করান। বিপদের লক্ষণে অবিলম্বে হাসপাতালে যান। "
            "আইবুপ্রোফেন বা অ্যাসপিরিন খাবেন না।"
        ),
        "source": "DGHS Bangladesh Bangla Health Guide",
        "category": "dengue_bangla",
    },
    {
        "content": (
            "When to go to hospital IMMEDIATELY in Bangladesh: "
            "fever above 103°F not reducing, difficulty breathing or shortness of breath, chest pain, "
            "severe abdominal pain, bleeding from any site, confusion, seizures, loss of consciousness, "
            "signs of severe dehydration (no urination for 6+ hours, sunken eyes), or rapidly spreading rash. "
            "Emergency number: 999. Shastho Batayon health helpline: 16263."
        ),
        "source": "Bangladesh Emergency Health Guidelines",
        "category": "emergency",
    },
    {
        "content": (
            "Kala-azar (Visceral Leishmaniasis) has historically affected northern Bangladesh "
            "(Mymensingh, Rajshahi, Rangpur divisions). Transmitted by sandfly bites. "
            "Symptoms: prolonged fever (weeks to months), weight loss, weakness, enlarged spleen and liver, "
            "darkening of skin. Diagnosis: rK39 rapid test. Free treatment is provided at government hospitals."
        ),
        "source": "IEDCR Kala-azar Bangladesh",
        "category": "kala_azar",
    },
]


def chunk_text(text: str, chunk_size: int = 650, overlap: int = 100) -> list[str]:
    """Split text into overlapping chunks preferring sentence boundaries (English & Bangla)."""
    cleaned = " ".join((text or "").replace("\r", "\n").split())
    if not cleaned:
        return []
    chunks: list[str] = []
    start = 0
    total = len(cleaned)
    while start < total:
        end = min(total, start + chunk_size)
        if end < total:
            cut = max(
                cleaned.rfind(". ", start + 200, end),
                cleaned.rfind("। ", start + 200, end),
                cleaned.rfind(" ", start + 200, end),
            )
            if cut > start:
                end = cut + 1
        piece = cleaned[start:end].strip()
        if len(piece) >= 40:
            chunks.append(piece)
        if end >= total:
            break
        start = max(end - overlap, start + 1)
    return chunks


def extract_file_text(file_path: Path) -> str:
    suffix = file_path.suffix.lower()
    if suffix == ".pdf":
        import fitz  # PyMuPDF

        doc = fitz.open(str(file_path))
        try:
            return "\n\n".join(page.get_text("text") for page in doc)
        finally:
            doc.close()
    if suffix in {".txt", ".md"}:
        return file_path.read_text(encoding="utf-8", errors="ignore")
    return ""


def load_data_dir_entries(data_dir: Path, chunk_size: int, overlap: int) -> list[dict]:
    if not data_dir.exists() or not data_dir.is_dir():
        log.info(f"Data directory '{data_dir}' does not exist or is empty — skipping file scan.")
        return []

    supported = {".pdf", ".txt", ".md"}
    files = sorted(p for p in data_dir.rglob("*") if p.is_file() and p.suffix.lower() in supported)
    if not files:
        log.info(f"No .pdf, .txt, or .md files found inside '{data_dir}'.")
        return []

    entries: list[dict] = []
    for path in files:
        rel = path.relative_to(data_dir)
        category = rel.parts[0].lower() if len(rel.parts) > 1 else "guideline"
        source = path.stem.replace("_", " ").replace("-", " ").strip()[:120]
        try:
            raw_text = extract_file_text(path)
        except Exception as exc:
            log.warning(f"Skipping '{rel}' — failed to extract text: {exc}")
            continue

        pieces = chunk_text(raw_text, chunk_size=chunk_size, overlap=overlap)
        if not pieces:
            log.warning(f"Skipping '{rel}' — no readable text (scanned PDFs need OCR first).")
            continue

        log.info(f"  • {rel}: {len(pieces)} chunks (source='{source}', category='{category}')")
        for idx, piece in enumerate(pieces, start=1):
            entries.append({
                "content": piece,
                "source": source,
                "category": category,
                "chunk_index": idx,
            })
    return entries


async def embed_with_jina(texts: list[str], batch_size: int = 32) -> list[list[float]]:
    if not JINA_API_KEY:
        raise RuntimeError("JINA_API_KEY is not set in .env")
    headers = {
        "Authorization": f"Bearer {JINA_API_KEY}",
        "Content-Type": "application/json",
    }
    all_vecs: list[list[float]] = []
    async with httpx.AsyncClient(timeout=30.0) as client:
        for i in range(0, len(texts), batch_size):
            batch = texts[i : i + batch_size]
            payload = {
                "model": JINA_EMBED_MODEL,
                "task": "retrieval.passage",
                "dimensions": JINA_EMBED_DIMENSIONS,
                "input": batch,
            }
            resp = await client.post(JINA_EMBEDDINGS_URL, json=payload, headers=headers)
            resp.raise_for_status()
            items = sorted(resp.json().get("data") or [], key=lambda x: int(x.get("index", 0)))
            all_vecs.extend(item["embedding"] for item in items)
            log.info(f"  Embedded {min(i + batch_size, len(texts))}/{len(texts)} chunks via Jina AI...")
    return all_vecs


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Ingest medical guidelines into MongoDB RAG knowledge_chunks.")
    parser.add_argument("--data-dir", default=str(REPO_ROOT / "data"), help="Folder containing .pdf/.txt/.md files.")
    parser.add_argument(
        "--embed-provider",
        choices=["auto", "jina", "local", "none"],
        default="auto",
        help="Embedding provider: auto (uses Jina if JINA_API_KEY set, else none), jina, local, or none.",
    )
    parser.add_argument("--no-embed", action="store_true", help="Alias for --embed-provider none.")
    parser.add_argument("--skip-builtin", action="store_true", help="Skip built-in sample Bangladesh chunks.")
    parser.add_argument("--reset", action="store_true", help="Clear ALL existing knowledge_chunks before inserting.")
    parser.add_argument("--chunk-size", type=int, default=650, help="Target chunk size in characters.")
    parser.add_argument("--overlap", type=int, default=100, help="Character overlap between consecutive chunks.")
    parser.add_argument("--batch-size", type=int, default=200, help="MongoDB insert batch size.")
    return parser.parse_args()


async def ingest(args: argparse.Namespace) -> None:
    if not MONGODB_URI:
        raise RuntimeError("MONGODB_URI is not set. Add it to .env before running ingest_rag.py.")

    provider = "none" if args.no_embed else args.embed_provider
    if provider == "auto":
        provider = "jina" if JINA_API_KEY else "none"

    log.info("=" * 60)
    log.info("NirovaAI — RAG Knowledge Base Ingestion")
    log.info(f"Embedding provider: {provider}" + (f" ({JINA_EMBED_MODEL}, {JINA_EMBED_DIMENSIONS}-dim)" if provider == "jina" else ""))
    log.info("=" * 60)

    entries: list[dict] = []
    if not args.skip_builtin:
        entries.extend(KNOWLEDGE_BASE)
        log.info(f"Loaded {len(KNOWLEDGE_BASE)} built-in Bangladesh guideline chunks.")

    data_entries = load_data_dir_entries(Path(args.data_dir), args.chunk_size, args.overlap)
    entries.extend(data_entries)

    if not entries:
        log.warning("No knowledge chunks to ingest. Drop .pdf/.txt/.md files into data/ or omit --skip-builtin.")
        return

    embedder = None
    if provider == "local":
        log.info("Loading local multilingual embedding model (paraphrase-multilingual-MiniLM-L12-v2)...")
        from sentence_transformers import SentenceTransformer

        embedder = SentenceTransformer("paraphrase-multilingual-MiniLM-L12-v2")
        log.info("Embedder ready.")

    client = AsyncIOMotorClient(MONGODB_URI)
    try:
        db = client[MONGODB_DB]
        collection = db["knowledge_chunks"]
        await client.admin.command("ping")
        log.info(f"MongoDB connected ({MONGODB_DB}).")

        if args.reset:
            deleted = await collection.delete_many({})
            log.info(f"Cleared all {deleted.deleted_count} existing chunks (--reset).")
        else:
            incoming_sources = sorted({e["source"] for e in entries})
            deleted = await collection.delete_many({"source": {"$in": incoming_sources}})
            if deleted.deleted_count:
                log.info(f"Replaced {deleted.deleted_count} existing chunks across {len(incoming_sources)} source(s).")

        now = datetime.now(timezone.utc)
        contextual_texts = [f"[{e['source']} | {e['category']}] {e['content']}" for e in entries]
        documents: list[dict] = []

        if provider == "jina":
            log.info(f"Computing Jina AI embeddings for {len(contextual_texts)} chunk(s)...")
            vectors = await embed_with_jina(contextual_texts)
            for entry, vec in zip(entries, vectors):
                documents.append({
                    **entry,
                    "embedding": vec,
                    "embedding_provider": "jina",
                    "embedding_model": JINA_EMBED_MODEL,
                    "created_at": now,
                })
        elif provider == "local" and embedder is not None:
            log.info(f"Computing local embeddings for {len(contextual_texts)} chunk(s)...")
            vectors = embedder.encode(contextual_texts, normalize_embeddings=True, batch_size=32, show_progress_bar=True)
            for entry, vec in zip(entries, vectors):
                documents.append({
                    **entry,
                    "embedding": vec.tolist(),
                    "embedding_provider": "local",
                    "embedding_model": "paraphrase-multilingual-MiniLM-L12-v2",
                    "created_at": now,
                })
        else:
            for entry in entries:
                documents.append({
                    **entry,
                    "created_at": now,
                })

        for i in range(0, len(documents), args.batch_size):
            batch = documents[i : i + args.batch_size]
            await collection.insert_many(batch)

        await collection.create_index([("content", "text")])
        await collection.create_index([("source", 1), ("category", 1)])

        total = await collection.count_documents({})
        log.info("=" * 60)
        log.info(f"Done! Inserted {len(documents)} chunks. Total in knowledge_chunks: {total}")
        log.info("=" * 60)
    finally:
        client.close()


if __name__ == "__main__":
    asyncio.run(ingest(parse_args()))
