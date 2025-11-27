#!/usr/bin/env python3
"""
Gemini-based Citation Impact Scorer

Evaluates how useful each source was in generating the actual answer.
Runs asynchronously in background threads and returns scores as they become available.
"""

import os
import logging
import json
from typing import List, Dict, Callable, Optional
from concurrent.futures import ThreadPoolExecutor, as_completed
from google import genai
from google.genai import types


class GeminiCitationScorer:
    """Score citation impact using Gemini LLM."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "gemini-2.5-flash",
        max_workers: int = 5
    ):
        """
        Initialize Gemini citation scorer.

        Args:
            api_key: Google API key (defaults to GOOGLE_API_KEY env var)
            model: Gemini model to use (gemini-2.5-flash recommended for speed)
            max_workers: Number of parallel scoring threads
        """
        self.api_key = api_key or os.getenv('GOOGLE_API_KEY') or os.getenv('GEMINI_API_KEY')
        if not self.api_key:
            raise ValueError("Google API key required. Set GOOGLE_API_KEY environment variable.")

        self.client = genai.Client(api_key=self.api_key)
        self.model = model
        self.max_workers = max_workers

        logging.info(f'GeminiCitationScorer initialized with {model}, {max_workers} workers')

    def score_source_impact(
        self,
        query: str,
        answer: str,
        source_text: str,
        source_title: str
    ) -> Dict:
        """
        Score how useful a source was for generating the answer.

        Args:
            query: Original user query
            answer: Generated answer text
            source_text: Text content from the source
            source_title: Title/name of the source

        Returns:
            Dict with 'score' (0-100), 'reasoning', and 'impact_level'
        """
        # Debug logging for inputs
        logging.debug(f'score_source_impact: Scoring "{source_title[:50]}"')
        logging.debug(f'score_source_impact:   Query: "{query[:100]}..."')
        logging.debug(f'score_source_impact:   Answer length: {len(answer)} chars')
        logging.debug(f'score_source_impact:   Source length: {len(source_text)} chars')

        # Use complete text for most accurate scoring
        answer_preview = answer  # Full answer text
        source_preview = source_text  # Full source text (no truncation)

        prompt = f"""Analyze how this source was used in generating the answer.

Query: "{query}"
Answer: "{answer_preview}"
Source text: "{source_preview}"

Tasks:
1. Score source relevance (0-100): 81-100=Critical, 61-80=High, 41-60=Moderate, 21-40=Low, 0-20=Minimal
2. Provide brief reasoning (5-10 words)
3. Extract the EXACT verbatim quote from the source that appears in or directly supports the answer
   - Must be word-for-word from the source
   - Should directly relate to the answer content
   - Use "N/A" only if source wasn't used at all

Return JSON:
{{"score": <number>, "reasoning": "<brief explanation>", "impact_level": "<Critical|High|Moderate|Low|Minimal>", "excerpt": "<verbatim quote from source or N/A>"}}"""

        try:
            response = self.client.models.generate_content(
                model=self.model,
                contents=[prompt],
                config=types.GenerateContentConfig(
                    temperature=0.3  # Slightly higher for faster generation
                    # No max_output_tokens limit - let model generate full response
                )
            )

            # Extract JSON from response
            if not response.text:
                # Log full response for debugging
                logging.debug(f'Empty response. Full response: {response}')
                logging.debug(f'Candidates: {response.candidates}')
                if response.candidates:
                    logging.debug(f'Finish reason: {response.candidates[0].finish_reason}')
                    logging.debug(f'Safety ratings: {response.candidates[0].safety_ratings if hasattr(response.candidates[0], "safety_ratings") else "N/A"}')
                raise ValueError(f"Empty response from API. Finish reason: {response.candidates[0].finish_reason if response.candidates else 'No candidates'}")

            response_text = response.text.strip()

            # Handle markdown code blocks
            if response_text.startswith('```'):
                response_text = response_text.split('```')[1]
                if response_text.startswith('json'):
                    response_text = response_text[4:]
                response_text = response_text.strip()

            result = json.loads(response_text)

            # Debug logging for LLM response
            score = result.get('score', 0)
            reasoning = result.get('reasoning', 'No reasoning provided')
            impact = result.get('impact_level', 'Unknown')
            excerpt = result.get('excerpt', 'N/A')
            logging.debug(f'score_source_impact: LLM returned score={score}/100, impact={impact}')
            logging.debug(f'score_source_impact: LLM reasoning: "{reasoning}"')
            logging.debug(f'score_source_impact: LLM excerpt: "{excerpt[:100]}..."' if len(excerpt) > 100 else f'score_source_impact: LLM excerpt: "{excerpt}"')

            return {
                'score': score,
                'reasoning': reasoning,
                'impact_level': impact,
                'excerpt': excerpt,
                'title': source_title
            }

        except Exception as e:
            logging.error(f'score_source_impact: Error scoring "{source_title}": {e}')
            return {
                'score': 0,
                'reasoning': f'Scoring error: {str(e)}',
                'impact_level': 'Error',
                'excerpt': 'N/A',
                'title': source_title
            }

    def score_sources_async(
        self,
        query: str,
        answer: str,
        sources: List[Dict],
        callback: Callable[[Dict], None],
        text_key: str = 'text',
        title_key: str = 'title'
    ):
        """
        Score multiple sources asynchronously with callback for each result.

        Args:
            query: Original user query
            answer: Generated answer text
            sources: List of source dictionaries
            callback: Function called with each scored result as it completes
            text_key: Key in source dict containing text
            title_key: Key in source dict containing title

        The callback receives: {
            'index': <original index in sources list>,
            'score': <0-100>,
            'reasoning': <explanation>,
            'impact_level': <Critical|High|Moderate|Low|Minimal>,
            'title': <source title>
        }
        """
        logging.debug(f'score_sources_async: Scoring {len(sources)} sources with {self.max_workers} workers')

        def score_with_index(idx_source):
            idx, source = idx_source
            result = self.score_source_impact(
                query=query,
                answer=answer,
                source_text=source.get(text_key, ''),
                source_title=source.get(title_key, f'Source {idx+1}')
            )
            result['index'] = idx
            return result

        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            # Submit all scoring tasks
            future_to_idx = {
                executor.submit(score_with_index, (idx, source)): idx
                for idx, source in enumerate(sources)
            }

            # Call callback as each completes
            completed = 0
            for future in as_completed(future_to_idx):
                try:
                    result = future.result()
                    completed += 1
                    logging.info(f'score_sources_async: Completed {completed}/{len(sources)} - {result["title"]}: {result["score"]}/100')
                    callback(result)
                except Exception as e:
                    idx = future_to_idx[future]
                    logging.error(f'score_sources_async: Error in worker for source {idx}: {e}')

        logging.info(f'score_sources_async: All {len(sources)} sources scored')

    def score_sources_sync(
        self,
        query: str,
        answer: str,
        sources: List[Dict],
        text_key: str = 'text',
        title_key: str = 'title'
    ) -> List[Dict]:
        """
        Score multiple sources and return all results when complete.

        Args:
            query: Original user query
            answer: Generated answer text
            sources: List of source dictionaries
            text_key: Key in source dict containing text
            title_key: Key in source dict containing title

        Returns:
            List of scored results sorted by score (highest first)
        """
        results = []

        def collect_result(result):
            results.append(result)

        self.score_sources_async(query, answer, sources, collect_result, text_key, title_key)

        # Sort by score
        results.sort(key=lambda x: x['score'], reverse=True)
        return results


# Example usage
if __name__ == '__main__':
    import time
    from dotenv import load_dotenv

    load_dotenv()  # Load environment variables
    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')

    # Sample data
    query = "What are the main challenges in AI startup funding?"

    answer = """AI startups face several unique funding challenges. Traditional VC metrics like revenue multiples
don't apply well to AI companies because of their different burn rates and longer time to revenue. The biggest
immediate challenge is securing compute resources - without access to GPUs, even the best ideas can't scale.
We're seeing new infrastructure deals where compute becomes equity. Additionally, AI companies need to prove
value differently than SaaS businesses."""

    sources = [
        {
            "title": "020_20VC_ OpenAI's Multi $BN Deal with AMD",
            "text": "The biggest challenge for AI startups today is securing compute resources. Without access to GPUs, even the best ideas can't scale. We're seeing a new class of infrastructure deals where compute becomes equity. Traditional cloud providers can't keep up with demand."
        },
        {
            "title": "027_20VC_ General Catalyst on Future of VC",
            "text": "AI companies face unique funding challenges. Traditional metrics don't apply - you can't evaluate an AI company the same way you'd evaluate a SaaS business. The burn multiples are different, the time to revenue is different. VCs need to understand this is a new category."
        },
        {
            "title": "015_20VC_ Deel CEO on Raising $300M",
            "text": "When we raised our Series B, the focus was entirely on unit economics and burn rate. Investors wanted to see a clear path to profitability within 18 months. We had to show strong revenue retention metrics."
        },
        {
            "title": "041_20VC_ Lovable CEO on $120M ARR",
            "text": "Our go-to-market strategy focused on product-led growth. We saw 40% month-over-month growth by focusing on developer experience and viral loops. The key was making the product so good that users became advocates."
        }
    ]

    scorer = GeminiCitationScorer(max_workers=4)

    print("\n" + "="*80)
    print("ASYNC SCORING (results appear as they complete)")
    print("="*80 + "\n")

    start_time = time.time()

    def print_result(result):
        elapsed = time.time() - start_time
        print(f"[{elapsed:.1f}s] Score: {result['score']:3d}/100 | {result['impact_level']:8s} | {result['title'][:50]}...")
        print(f"       → {result['reasoning']}")
        print()

    scorer.score_sources_async(query, answer, sources, print_result)

    total_time = time.time() - start_time
    print(f"\nTotal time: {total_time:.2f}s (with {scorer.max_workers} parallel threads)")

    print("\n" + "="*80)
    print("SYNC SCORING (sorted by impact)")
    print("="*80 + "\n")

    results = scorer.score_sources_sync(query, answer, sources)

    for i, result in enumerate(results, 1):
        print(f"{i}. [{result['score']:3d}/100] {result['impact_level']:10s} - {result['title']}")
        print(f"   {result['reasoning']}")
        print()
