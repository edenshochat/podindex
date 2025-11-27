#!/usr/bin/env python3
"""
Research: Citation Scoring with OpenAI Infrastructure

Explores multiple approaches to score citation relevance/quality:
1. Embedding-based similarity (text-embedding-3-small/large)
2. GPT-as-judge (GPT-4o-mini for cost-effectiveness)
3. Hybrid approach (embeddings + LLM validation)
"""

import os
import json
from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI
import numpy as np

# Load environment
load_dotenv()
openai_api_key = os.getenv('OPENAI_API_KEY')

if not openai_api_key:
    print("Error: OPENAI_API_KEY not set")
    print("Set it with: export OPENAI_API_KEY='your-key-here'")
    exit(1)

client = OpenAI(api_key=openai_api_key)

# Sample data for testing
query = "What are the main challenges in AI startup funding?"

sources = [
    {
        "title": "020_20VC_ OpenAI's Multi $BN Deal with AMD",
        "text": "The biggest challenge for AI startups today is securing compute resources. Without access to GPUs, even the best ideas can't scale. We're seeing a new class of infrastructure deals where compute becomes equity."
    },
    {
        "title": "015_20VC_ Deel CEO on Raising $300M",
        "text": "When we raised our Series B, the focus was entirely on unit economics and burn rate. Investors wanted to see a clear path to profitability within 18 months."
    },
    {
        "title": "027_20VC_ General Catalyst on Future of VC",
        "text": "AI companies face unique funding challenges. Traditional metrics don't apply - you can't evaluate an AI company the same way you'd evaluate a SaaS business. The burn multiples are different, the time to revenue is different."
    },
    {
        "title": "041_20VC_ Lovable CEO on $120M ARR",
        "text": "Our go-to-market strategy focused on product-led growth. We saw 40% month-over-month growth by focusing on developer experience and viral loops."
    }
]

print("="*80)
print("APPROACH 1: Embedding-Based Similarity Scoring")
print("="*80)
print()

def get_embedding(text, model="text-embedding-3-small"):
    """Get embedding from OpenAI API."""
    response = client.embeddings.create(
        input=text,
        model=model
    )
    return response.data[0].embedding

def cosine_similarity(a, b):
    """Calculate cosine similarity between two vectors."""
    return np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))

# Get query embedding
print(f"Query: '{query}'")
print()
query_embedding = get_embedding(query)

# Score each source
print("Embedding Similarity Scores:")
print("-"*80)

embedding_scores = []
for source in sources:
    source_embedding = get_embedding(source["text"])
    similarity = cosine_similarity(query_embedding, source_embedding)
    embedding_scores.append({
        "title": source["title"],
        "score": similarity,
        "text": source["text"][:100] + "..."
    })

# Sort by score
embedding_scores.sort(key=lambda x: x["score"], reverse=True)

for i, result in enumerate(embedding_scores, 1):
    print(f"{i}. Score: {result['score']:.4f} - {result['title']}")
    print(f"   {result['text']}")
    print()

print()
print("="*80)
print("APPROACH 2: GPT-as-Judge Scoring")
print("="*80)
print()

def gpt_score_relevance(query, source_text, source_title):
    """Use GPT to score relevance of source to query."""
    prompt = f"""You are evaluating the relevance of a source document to a user's query.

Query: "{query}"

Source: {source_title}
Text: "{source_text}"

Rate the relevance of this source to answering the query on a scale of 0-100:
- 0-20: Not relevant at all
- 21-40: Tangentially related
- 41-60: Somewhat relevant
- 61-80: Quite relevant
- 81-100: Highly relevant and directly addresses the query

Respond with ONLY a JSON object in this format:
{{"score": <number 0-100>, "reasoning": "<brief 1-sentence explanation>"}}"""

    response = client.chat.completions.create(
        model="gpt-4o-mini",  # Cost-effective for scoring
        messages=[
            {"role": "system", "content": "You are a relevance scoring system. Always respond with valid JSON."},
            {"role": "user", "content": prompt}
        ],
        temperature=0.1,  # Low temperature for consistency
        response_format={"type": "json_object"}
    )

    return json.loads(response.choices[0].message.content)

print("GPT-4o-mini Relevance Scores:")
print("-"*80)

gpt_scores = []
for source in sources:
    result = gpt_score_relevance(query, source["text"], source["title"])
    gpt_scores.append({
        "title": source["title"],
        "score": result["score"],
        "reasoning": result["reasoning"],
        "text": source["text"][:100] + "..."
    })

# Sort by score
gpt_scores.sort(key=lambda x: x["score"], reverse=True)

for i, result in enumerate(gpt_scores, 1):
    print(f"{i}. Score: {result['score']}/100 - {result['title']}")
    print(f"   Reasoning: {result['reasoning']}")
    print(f"   Text: {result['text']}")
    print()

print()
print("="*80)
print("APPROACH 3: Hybrid Scoring (Embeddings + GPT Validation)")
print("="*80)
print()

def hybrid_score(query, source, embedding_weight=0.4, gpt_weight=0.6):
    """
    Combine embedding similarity and GPT scoring.

    Args:
        embedding_weight: Weight for embedding score (0-1)
        gpt_weight: Weight for GPT score (0-1)
    """
    # Get embedding score (0-1 range)
    query_emb = get_embedding(query)
    source_emb = get_embedding(source["text"])
    emb_score = cosine_similarity(query_emb, source_emb)

    # Get GPT score (0-100 range, normalize to 0-1)
    gpt_result = gpt_score_relevance(query, source["text"], source["title"])
    gpt_score_normalized = gpt_result["score"] / 100

    # Weighted combination
    final_score = (emb_score * embedding_weight) + (gpt_score_normalized * gpt_weight)

    return {
        "title": source["title"],
        "embedding_score": emb_score,
        "gpt_score": gpt_result["score"],
        "hybrid_score": final_score,
        "reasoning": gpt_result["reasoning"]
    }

print("Hybrid Scores (40% embeddings, 60% GPT):")
print("-"*80)

hybrid_scores = []
for source in sources:
    result = hybrid_score(query, source)
    hybrid_scores.append(result)

hybrid_scores.sort(key=lambda x: x["hybrid_score"], reverse=True)

for i, result in enumerate(hybrid_scores, 1):
    print(f"{i}. Hybrid: {result['hybrid_score']:.4f} - {result['title']}")
    print(f"   Embedding: {result['embedding_score']:.4f} | GPT: {result['gpt_score']}/100")
    print(f"   {result['reasoning']}")
    print()

print()
print("="*80)
print("COST ANALYSIS")
print("="*80)
print()

print("For 10 sources per query:")
print()
print("Embedding Approach (text-embedding-3-small):")
print("  - Cost: ~$0.00002 per source = $0.0002 total")
print("  - Speed: ~100ms total (parallel)")
print("  - Accuracy: Good for semantic similarity")
print()
print("GPT-as-Judge Approach (gpt-4o-mini):")
print("  - Cost: ~$0.0003 per source = $0.003 total")
print("  - Speed: ~1-2s total (can parallelize)")
print("  - Accuracy: Excellent, provides reasoning")
print()
print("Hybrid Approach:")
print("  - Cost: ~$0.00032 per source = $0.0032 total")
print("  - Speed: ~1-2s total")
print("  - Accuracy: Best of both worlds")
print()

print("="*80)
print("RECOMMENDATIONS")
print("="*80)
print()
print("1. FAST & CHEAP: Embeddings only")
print("   - Use for real-time filtering")
print("   - Filter to top 20 chunks, then use GPT on those")
print()
print("2. ACCURATE & EXPLAINABLE: GPT-as-judge")
print("   - Use for final ranking of top candidates")
print("   - Provides reasoning for transparency")
print()
print("3. BEST QUALITY: Hybrid approach")
print("   - Embeddings for initial fast filtering (top 20)")
print("   - GPT to re-rank and validate top 10")
print("   - Balance of speed, cost, and accuracy")
print()

print("="*80)
print("INTEGRATION STRATEGY")
print("="*80)
print()
print("Recommended two-stage pipeline:")
print()
print("Stage 1 (Fast Filter): Embedding similarity")
print("  - Gemini retrieves top_k=20 chunks")
print("  - OpenAI embeddings score all 20 chunks")
print("  - Keep top 10 by embedding score")
print()
print("Stage 2 (Precise Ranking): GPT scoring")
print("  - GPT-4o-mini scores the top 10 chunks")
print("  - Filter by minimum GPT score (e.g., 60/100)")
print("  - Display 3-7 highest-scoring sources with reasoning")
print()
print("Total cost per query: ~$0.004")
print("Total time: ~1.5 seconds")
print()
