# embedding_generator.py

import os
from functools import lru_cache
from typing import Optional, List
from sentence_transformers import SentenceTransformer

# Default to new model; allow override via env
DEFAULT_MODEL = os.getenv(
    "EMBEDDING_MODEL",
    "sentence-transformers/all-mpnet-base-v2"  # previous model 'sentence-transformers/all-MiniLM-L6-v2'
)

@lru_cache(maxsize=1)     # keep up to 1 models cached
def load_model(model_name: Optional[str] = None) -> SentenceTransformer:
    """
    Load and cache a SentenceTransformer once per process.
    If model_name is None, use DEFAULT_MODEL (from EMBEDDING_MODEL env or default).
    """
    name = model_name or DEFAULT_MODEL
    return SentenceTransformer(name)   # will use CPU/GPU automatically if available

def generate_embeddings(model: SentenceTransformer, texts: List[str]) -> List[List[float]]:
    # Return Python lists (not tensors), normalized for cosine similarity
    vecs = model.encode(
        texts,
        convert_to_numpy=True,
        normalize_embeddings=True, # ensures consistent retrieval
        show_progress_bar=False,   # no tqdm “Batches” bar
    )
    return vecs.tolist()
