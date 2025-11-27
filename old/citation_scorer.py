#!/usr/bin/env python3
"""
Citation Scoring Module using OpenAI Infrastructure

Provides multiple scoring strategies for grounding chunks:
1. Embedding-based similarity (fast, cheap)
2. GPT-as-judge (accurate, explainable)
3. Hybrid approach (best quality)
"""

import os
import logging
from typing import List, Dict, Optional, Literal
from concurrent.futures import ThreadPoolExecutor, as_completed
import numpy as np
from openai import OpenAI
import json


class CitationScorer:
    """Score citation relevance using OpenAI infrastructure."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        embedding_model: str = "text-embedding-3-small",
        llm_model: str = "gpt-4o-mini"
    ):
        """
        Initialize citation scorer.

        Args:
            api_key: OpenAI API key (defaults to OPENAI_API_KEY env var)
            embedding_model: Embedding model to use (text-embedding-3-small/large)
            llm_model: LLM model for GPT-as-judge (gpt-4o-mini recommended)
        """
        self.api_key = api_key or os.getenv('OPENAI_API_KEY')
        if not self.api_key:
            raise ValueError("OpenAI API key required. Set OPENAI_API_KEY environment variable.")

        self.client = OpenAI(api_key=self.api_key)
        self.embedding_model = embedding_model
        self.llm_model = llm_model

        logging.info(f'CitationScorer initialized with {embedding_model} and {llm_model}')

    def get_embedding(self, text: str) -> List[float]:
        """Get embedding vector for text."""
        response = self.client.embeddings.create(
            input=text,
            model=self.embedding_model
        )
        return response.data[0].embedding

    @staticmethod
    def cosine_similarity(a: List[float], b: List[float]) -> float:
        """Calculate cosine similarity between two vectors."""
        a_np = np.array(a)
        b_np = np.array(b)
        return float(np.dot(a_np, b_np) / (np.linalg.norm(a_np) * np.linalg.norm(b_np)))

    def score_by_embeddings(
        self,
        query: str,
        chunks: List[Dict],
        text_key: str = 'text'
    ) -> List[Dict]:
        """
        Score chunks by embedding similarity to query.

        Args:
            query: User's query text
            chunks: List of chunk dictionaries
            text_key: Key in chunk dict containing text to score

        Returns:
            List of chunks with 'embedding_score' added (0-1 range)
        """
        logging.debug(f'score_by_embeddings: Scoring {len(chunks)} chunks')

        # Get query embedding
        query_embedding = self.get_embedding(query)

        # Score each chunk
        for chunk in chunks:
            chunk_text = chunk.get(text_key, '')
            if not chunk_text:
                chunk['embedding_score'] = 0.0
                continue

            chunk_embedding = self.get_embedding(chunk_text)
            chunk['embedding_score'] = self.cosine_similarity(query_embedding, chunk_embedding)

        logging.info(f'score_by_embeddings: Scored {len(chunks)} chunks')
        return chunks

    def score_by_gpt(
        self,
        query: str,
        chunk: Dict,
        text_key: str = 'text',
        title_key: str = 'title'
    ) -> Dict:
        """
        Score a single chunk using GPT-as-judge.

        Args:
            query: User's query text
            chunk: Chunk dictionary
            text_key: Key in chunk dict containing text
            title_key: Key in chunk dict containing title

        Returns:
            Dict with 'gpt_score' (0-100) and 'gpt_reasoning' added
        """
        chunk_text = chunk.get(text_key, '')
        chunk_title = chunk.get(title_key, 'Unknown')

        prompt = f"""You are evaluating the relevance of a source document to a user's query.

Query: "{query}"

Source: {chunk_title}
Text: "{chunk_text[:500]}..."

Rate the relevance of this source to answering the query on a scale of 0-100:
- 0-20: Not relevant at all
- 21-40: Tangentially related
- 41-60: Somewhat relevant
- 61-80: Quite relevant
- 81-100: Highly relevant and directly addresses the query

Respond with ONLY a JSON object in this format:
{{"score": <number 0-100>, "reasoning": "<brief 1-sentence explanation>"}}"""

        try:
            response = self.client.chat.completions.create(
                model=self.llm_model,
                messages=[
                    {"role": "system", "content": "You are a relevance scoring system. Always respond with valid JSON."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.1,
                response_format={"type": "json_object"}
            )

            result = json.loads(response.choices[0].message.content)
            chunk['gpt_score'] = result['score']
            chunk['gpt_reasoning'] = result['reasoning']

        except Exception as e:
            logging.error(f'score_by_gpt: Error scoring chunk: {e}')
            chunk['gpt_score'] = 0
            chunk['gpt_reasoning'] = f'Error: {str(e)}'

        return chunk

    def score_by_gpt_batch(
        self,
        query: str,
        chunks: List[Dict],
        text_key: str = 'text',
        title_key: str = 'title',
        max_workers: int = 5
    ) -> List[Dict]:
        """
        Score multiple chunks using GPT-as-judge in parallel.

        Args:
            query: User's query text
            chunks: List of chunk dictionaries
            text_key: Key in chunk dict containing text
            title_key: Key in chunk dict containing title
            max_workers: Number of parallel requests

        Returns:
            List of chunks with 'gpt_score' and 'gpt_reasoning' added
        """
        logging.debug(f'score_by_gpt_batch: Scoring {len(chunks)} chunks with {max_workers} workers')

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(self.score_by_gpt, query, chunk, text_key, title_key): chunk
                for chunk in chunks
            }

            for future in as_completed(futures):
                try:
                    future.result()  # Updates chunk in place
                except Exception as e:
                    logging.error(f'score_by_gpt_batch: Error in worker: {e}')

        logging.info(f'score_by_gpt_batch: Scored {len(chunks)} chunks')
        return chunks

    def score_hybrid(
        self,
        query: str,
        chunks: List[Dict],
        text_key: str = 'text',
        title_key: str = 'title',
        embedding_weight: float = 0.4,
        gpt_weight: float = 0.6,
        max_workers: int = 5
    ) -> List[Dict]:
        """
        Score chunks using hybrid approach (embeddings + GPT).

        Args:
            query: User's query text
            chunks: List of chunk dictionaries
            text_key: Key in chunk dict containing text
            title_key: Key in chunk dict containing title
            embedding_weight: Weight for embedding score (0-1)
            gpt_weight: Weight for GPT score (0-1)
            max_workers: Number of parallel GPT requests

        Returns:
            List of chunks with 'hybrid_score', 'embedding_score', 'gpt_score', 'gpt_reasoning' added
        """
        logging.debug(f'score_hybrid: Scoring {len(chunks)} chunks')

        # Step 1: Fast embedding scoring
        chunks = self.score_by_embeddings(query, chunks, text_key)

        # Step 2: GPT scoring in parallel
        chunks = self.score_by_gpt_batch(query, chunks, text_key, title_key, max_workers)

        # Step 3: Combine scores
        for chunk in chunks:
            emb_score = chunk.get('embedding_score', 0.0)
            gpt_score = chunk.get('gpt_score', 0) / 100  # Normalize to 0-1

            chunk['hybrid_score'] = (emb_score * embedding_weight) + (gpt_score * gpt_weight)

        logging.info(f'score_hybrid: Scored {len(chunks)} chunks')
        return chunks

    def filter_and_rank(
        self,
        chunks: List[Dict],
        method: Literal['embedding', 'gpt', 'hybrid'] = 'hybrid',
        min_score: float = 0.6,
        top_k: Optional[int] = None
    ) -> List[Dict]:
        """
        Filter and rank chunks by score.

        Args:
            chunks: List of scored chunks
            method: Scoring method used ('embedding', 'gpt', 'hybrid')
            min_score: Minimum score threshold (0-1 for embedding/hybrid, 0-100 for gpt)
            top_k: Return only top K chunks (None = all above threshold)

        Returns:
            Filtered and sorted list of chunks
        """
        score_key = f'{method}_score'

        # Filter by minimum score
        if method == 'gpt':
            filtered = [c for c in chunks if c.get(score_key, 0) >= min_score]
        else:
            filtered = [c for c in chunks if c.get(score_key, 0.0) >= min_score]

        # Sort by score
        filtered.sort(key=lambda x: x.get(score_key, 0), reverse=True)

        # Apply top_k limit
        if top_k:
            filtered = filtered[:top_k]

        logging.info(f'filter_and_rank: {len(filtered)}/{len(chunks)} chunks passed threshold (method={method}, min_score={min_score})')
        return filtered


# Example usage
if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')

    # Sample data
    query = "How do AI startups approach fundraising?"
    chunks = [
        {
            "title": "020_20VC_ AI Funding Trends",
            "text": "The biggest challenge for AI startups today is securing compute resources. Traditional VCs are hesitant to fund infrastructure-heavy models."
        },
        {
            "title": "027_20VC_ Future of VC",
            "text": "AI companies face unique funding challenges. Traditional metrics don't apply - you can't evaluate an AI company the same way."
        },
        {
            "title": "041_20VC_ SaaS Growth",
            "text": "Our go-to-market strategy focused on product-led growth with viral loops."
        }
    ]

    # Initialize scorer
    scorer = CitationScorer()

    # Method 1: Embeddings only (fastest, cheapest)
    print("\n1. EMBEDDING SCORES:")
    print("="*60)
    scored_emb = scorer.score_by_embeddings(query, chunks.copy())
    for chunk in sorted(scored_emb, key=lambda x: x['embedding_score'], reverse=True):
        print(f"  {chunk['embedding_score']:.3f} - {chunk['title']}")

    # Method 2: GPT-as-judge (most accurate, explainable)
    print("\n2. GPT SCORES:")
    print("="*60)
    scored_gpt = scorer.score_by_gpt_batch(query, chunks.copy())
    for chunk in sorted(scored_gpt, key=lambda x: x['gpt_score'], reverse=True):
        print(f"  {chunk['gpt_score']:3d}/100 - {chunk['title']}")
        print(f"      → {chunk['gpt_reasoning']}")

    # Method 3: Hybrid (best quality)
    print("\n3. HYBRID SCORES:")
    print("="*60)
    scored_hybrid = scorer.score_hybrid(query, chunks.copy())
    for chunk in sorted(scored_hybrid, key=lambda x: x['hybrid_score'], reverse=True):
        print(f"  {chunk['hybrid_score']:.3f} - {chunk['title']}")
        print(f"      Embedding: {chunk['embedding_score']:.3f} | GPT: {chunk['gpt_score']}/100")

    # Method 4: Filter and rank
    print("\n4. FILTERED RESULTS (hybrid score >= 0.6, top 2):")
    print("="*60)
    filtered = scorer.filter_and_rank(scored_hybrid, method='hybrid', min_score=0.6, top_k=2)
    for i, chunk in enumerate(filtered, 1):
        print(f"{i}. {chunk['title']} (score: {chunk['hybrid_score']:.3f})")
        print(f"   {chunk['gpt_reasoning']}")
