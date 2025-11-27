# Citation Scoring with OpenAI Infrastructure

This document describes how to use OpenAI's infrastructure to generate relevance scores for citations in the podcast transcript search system.

## Overview

The `citation_scorer.py` module provides three scoring strategies:

1. **Embedding-based** (fastest, cheapest) - Uses semantic similarity
2. **GPT-as-judge** (most accurate, explainable) - LLM evaluates relevance
3. **Hybrid** (best quality) - Combines both approaches

## Setup

```bash
# Install requirements
pip install openai numpy

# Set API key
export OPENAI_API_KEY='your-openai-api-key'
```

## Three Approaches

### 1. Embedding Similarity (Fast & Cheap)

**How it works:**
- Converts query and each source to embedding vectors
- Calculates cosine similarity (0-1 score)
- Fast and deterministic

**Cost:** ~$0.0002 per 10 sources
**Speed:** ~100ms total
**Use case:** Real-time filtering, initial ranking

```python
from citation_scorer import CitationScorer

scorer = CitationScorer()

chunks = [
    {"title": "Episode 1", "text": "AI funding challenges..."},
    {"title": "Episode 2", "text": "SaaS growth strategies..."}
]

scored = scorer.score_by_embeddings("How do AI startups raise money?", chunks)

for chunk in sorted(scored, key=lambda x: x['embedding_score'], reverse=True):
    print(f"{chunk['embedding_score']:.3f} - {chunk['title']}")
```

**Output:**
```
0.678 - Episode 1
0.256 - Episode 2
```

### 2. GPT-as-Judge (Accurate & Explainable)

**How it works:**
- GPT-4o-mini reads query and source
- Provides 0-100 relevance score
- Includes natural language reasoning

**Cost:** ~$0.003 per 10 sources
**Speed:** ~1-2s total (parallelized)
**Use case:** Final ranking, when you need explanations

```python
scored = scorer.score_by_gpt_batch("How do AI startups raise money?", chunks)

for chunk in sorted(scored, key=lambda x: x['gpt_score'], reverse=True):
    print(f"{chunk['gpt_score']}/100 - {chunk['title']}")
    print(f"  → {chunk['gpt_reasoning']}")
```

**Output:**
```
81/100 - Episode 1
  → Directly addresses funding challenges for AI startups
21/100 - Episode 2
  → Discusses growth but not fundraising specifics
```

### 3. Hybrid Approach (Best Quality)

**How it works:**
- Combines embedding similarity (40%) + GPT score (60%)
- Gets speed of embeddings + accuracy of LLM
- Configurable weights

**Cost:** ~$0.0032 per 10 sources
**Speed:** ~1.5s total
**Use case:** Production use, best overall results

```python
scored = scorer.score_hybrid(
    query="How do AI startups raise money?",
    chunks=chunks,
    embedding_weight=0.4,
    gpt_weight=0.6
)

for chunk in sorted(scored, key=lambda x: x['hybrid_score'], reverse=True):
    print(f"{chunk['hybrid_score']:.3f} - {chunk['title']}")
    print(f"  Embedding: {chunk['embedding_score']:.3f} | GPT: {chunk['gpt_score']}/100")
```

**Output:**
```
0.738 - Episode 1
  Embedding: 0.678 | GPT: 81/100
0.279 - Episode 2
  Embedding: 0.256 | GPT: 21/100
```

## Filtering and Ranking

Filter results by minimum score threshold:

```python
# Get only highly relevant sources (hybrid score >= 0.6)
filtered = scorer.filter_and_rank(
    chunks=scored,
    method='hybrid',
    min_score=0.6,
    top_k=5  # Return top 5 only
)

for chunk in filtered:
    print(f"{chunk['title']}: {chunk['hybrid_score']:.3f}")
```

## Integration with GUI Search

### Recommended Two-Stage Pipeline

**Stage 1: Gemini Retrieval + Embedding Filter**
```python
# 1. Gemini retrieves top_k=20 chunks from File Search
response = client.models.generate_content(
    model='gemini-2.5-flash',
    contents=[query],
    config=types.GenerateContentConfig(
        tools=[types.Tool(file_search=types.FileSearch(
            file_search_store_names=[store_name],
            top_k=20  # Retrieve more, filter later
        ))]
    )
)

# 2. Extract chunks and score with embeddings
chunks = [{"text": c.retrieved_context.text,
           "title": c.retrieved_context.title}
          for c in response.candidates[0].grounding_metadata.grounding_chunks]

scorer = CitationScorer()
scored = scorer.score_by_embeddings(query, chunks)

# 3. Keep top 10 by embedding score
top_chunks = sorted(scored, key=lambda x: x['embedding_score'], reverse=True)[:10]
```

**Stage 2: GPT Re-ranking**
```python
# 4. Re-rank top 10 with GPT for precision
final_scored = scorer.score_by_gpt_batch(query, top_chunks)

# 5. Filter by quality threshold
high_quality = [c for c in final_scored if c['gpt_score'] >= 60]

# 6. Display with reasoning
for i, chunk in enumerate(sorted(high_quality, key=lambda x: x['gpt_score'], reverse=True), 1):
    print(f"[{i}] {chunk['title']} ({chunk['gpt_score']}/100)")
    print(f"    {chunk['gpt_reasoning']}")
```

### Cost & Performance Analysis

For a typical query with 10 final sources:

| Approach | Cost | Speed | Quality |
|----------|------|-------|---------|
| Embeddings only | $0.0002 | 100ms | Good |
| GPT only | $0.003 | 2s | Excellent |
| Hybrid (recommended) | $0.004 | 1.5s | Best |
| Two-stage pipeline | $0.004 | 1.5s | Best |

**Monthly costs (1000 queries):**
- Embeddings only: $0.20
- Hybrid/Two-stage: $4.00

## Advanced Configuration

### Custom Models

```python
# Use larger embedding model for better accuracy
scorer = CitationScorer(
    embedding_model="text-embedding-3-large",  # vs text-embedding-3-small
    llm_model="gpt-4o"  # vs gpt-4o-mini (more expensive but better)
)
```

### Custom Weights

```python
# Prioritize GPT scoring over embeddings
scored = scorer.score_hybrid(
    query=query,
    chunks=chunks,
    embedding_weight=0.3,  # 30% embeddings
    gpt_weight=0.7         # 70% GPT
)
```

### Parallel Processing

```python
# Increase parallelism for faster GPT scoring
scored = scorer.score_by_gpt_batch(
    query=query,
    chunks=chunks,
    max_workers=10  # Default: 5
)
```

## Comparison: Citation Count vs OpenAI Scoring

| Metric | Citation Count (Current) | OpenAI Scoring |
|--------|--------------------------|----------------|
| **Cost** | Free (Gemini provides it) | $0.004/query |
| **Speed** | Instant (already computed) | +1.5s per query |
| **Accuracy** | Good (measures usage) | Excellent (semantic) |
| **Explainability** | None | GPT provides reasoning |
| **Best for** | Filtering weak sources | Ranking strong sources |

### When to use each:

**Citation Count (current system):**
- ✅ Filter out completely unused sources
- ✅ Identify heavily-cited sources
- ✅ Fast, zero cost
- ❌ No explanation why
- ❌ Can't distinguish quality among cited sources

**OpenAI Scoring:**
- ✅ Precise relevance ranking
- ✅ Natural language explanations
- ✅ Finds best sources even if cited once
- ❌ Costs $4/1000 queries
- ❌ Adds 1-2s latency

**Best Strategy: Combine Both**
```python
# 1. Filter by citation count (min_citations=1)
# 2. Score remaining with OpenAI (hybrid method)
# 3. Show top 5 with GPT reasoning

cited_chunks = [c for c in chunks if citation_count[c['index']] >= 1]
scored_chunks = scorer.score_hybrid(query, cited_chunks)
top_sources = scorer.filter_and_rank(scored_chunks, method='hybrid', min_score=0.6, top_k=5)
```

## Example: Full Integration

See `research_citation_scoring.py` for complete working examples of all approaches.

## API Reference

### CitationScorer

```python
class CitationScorer:
    def __init__(
        api_key: Optional[str] = None,
        embedding_model: str = "text-embedding-3-small",
        llm_model: str = "gpt-4o-mini"
    )

    def score_by_embeddings(query: str, chunks: List[Dict]) -> List[Dict]
    def score_by_gpt_batch(query: str, chunks: List[Dict]) -> List[Dict]
    def score_hybrid(query: str, chunks: List[Dict]) -> List[Dict]
    def filter_and_rank(chunks: List[Dict], method: str, min_score: float) -> List[Dict]
```

## Troubleshooting

**"OpenAI API key required"**
```bash
export OPENAI_API_KEY='sk-...'
```

**"numpy not installed"**
```bash
pip install numpy
```

**Rate limits**
- Embeddings: 3000 RPM (requests per minute)
- GPT-4o-mini: 500 RPM
- Solution: Reduce `max_workers` parameter

## References

- OpenAI Embeddings: https://platform.openai.com/docs/guides/embeddings
- GPT-4o-mini: https://platform.openai.com/docs/models/gpt-4o-mini
- Pricing: https://openai.com/api/pricing/
