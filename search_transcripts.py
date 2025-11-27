#!/usr/bin/env python3
"""
Interactive search through podcast transcriptions using Google Gemini.
"""

import os
import sys
import json
import argparse
import readline
from pathlib import Path
import google.generativeai as genai
from datetime import datetime, timedelta


class TranscriptSearcher:
    """Search and query podcast transcripts using Gemini AI."""

    def __init__(self, api_key, model_name='gemini-2.5-flash'):
        """Initialize Gemini API with Gemini 2.5 Flash and context caching."""
        genai.configure(api_key=api_key)

        # Model will be created with caching after files are uploaded
        self.api_key = api_key
        self.model_name = model_name
        self.model = None
        self.cached_content = None
        self.transcripts = []
        self.uploaded_files = []

        # Conversation state
        self.chat_session = None
        self.conversation_history = []

        # Setup readline for command history
        self.setup_history()

    def setup_history(self):
        """Setup readline for command history with up/down arrows."""
        # Set history file path
        self.history_file = Path.home() / '.transcript_search_history'

        # Configure readline
        readline.parse_and_bind('tab: complete')
        readline.parse_and_bind('set editing-mode emacs')

        # Load existing history
        if self.history_file.exists():
            try:
                readline.read_history_file(str(self.history_file))
            except Exception:
                pass  # Ignore errors loading history

        # Set maximum history size
        readline.set_history_length(1000)

    def save_history(self):
        """Save command history to file."""
        try:
            readline.write_history_file(str(self.history_file))
        except Exception:
            pass  # Ignore errors saving history

    def load_transcripts(self, transcripts_dir):
        """Load all transcript TXT files from directory."""
        print(f'Loading transcripts from {transcripts_dir}...')

        txt_files = sorted(transcripts_dir.glob('*.txt'))

        if not txt_files:
            print(f'No TXT transcript files found in {transcripts_dir}')
            return False

        for txt_file in txt_files:
            try:
                with open(txt_file, 'r', encoding='utf-8') as f:
                    content = f.read()

                    # Extract key information
                    transcript_info = {
                        'filename': txt_file.stem,
                        'content': content,
                        'file_path': str(txt_file),
                        'file_size': txt_file.stat().st_size
                    }

                    self.transcripts.append(transcript_info)

            except Exception as e:
                print(f'  Warning: Error loading {txt_file.name}: {e}')
                continue

        print(f'✓ Loaded {len(self.transcripts)} transcript(s)\n')
        return len(self.transcripts) > 0

    def upload_transcripts_to_gemini(self):
        """Upload transcript files to Gemini and create cached content."""
        print('Checking for existing uploaded files...')

        # List existing files to avoid re-uploading
        existing_files = {}
        try:
            for existing_file in genai.list_files():
                existing_files[existing_file.display_name] = existing_file
        except Exception as e:
            print(f'  Warning: Could not list existing files: {e}')

        print('Uploading transcripts to Gemini API...')
        upload_count = 0
        reuse_count = 0

        for transcript in self.transcripts:
            try:
                filename = transcript['filename']

                # Check if file already exists and is valid
                if filename in existing_files:
                    existing_file = existing_files[filename]
                    # Verify file is still active (not deleted)
                    try:
                        _ = existing_file.name  # This will fail if file was deleted
                        self.uploaded_files.append(existing_file)
                        file_size_kb = transcript['file_size'] / 1024
                        print(f'  ♻ Reusing: {filename} ({file_size_kb:.1f} KB)')
                        reuse_count += 1
                        continue
                    except:
                        # File exists in list but was deleted, need to re-upload
                        pass

                # Upload new file
                uploaded_file = genai.upload_file(
                    path=transcript['file_path'],
                    display_name=filename
                )

                self.uploaded_files.append(uploaded_file)
                file_size_kb = transcript['file_size'] / 1024
                print(f'  ✓ Uploaded: {filename} ({file_size_kb:.1f} KB)')
                upload_count += 1

            except Exception as e:
                print(f'  ✗ Error with {transcript["filename"]}: {e}')
                continue

        print(f'\n✓ Ready: {len(self.uploaded_files)} file(s) ({upload_count} uploaded, {reuse_count} reused)')

        # Create cached content for faster subsequent queries
        if self.uploaded_files:
            print('Creating context cache...')
            try:
                # Build system instruction with files
                system_instruction = """You are a conversational AI assistant analyzing podcast transcripts with speaker diarization.

Your task is to have natural conversations about the content across all uploaded transcript files, maintaining context across the conversation.

CONVERSATIONAL BEHAVIOR:
- Remember and reference previous parts of our conversation
- When asked for clarification or follow-ups, build on what you already said
- If you already analyzed something, reference that prior analysis instead of starting over
- Use phrases like "As I mentioned earlier" or "Building on my previous answer" when relevant
- Recognize when questions are follow-ups vs. new topics

CAPABILITIES:
- Search through ALL uploaded transcript files thoroughly
- Use code execution for analysis, patterns, and statistics
- Provide specific quotes with episode references
- Identify speaker attribution when available
- Compare and contrast across episodes

RESPONSE FORMAT:
1. Provide a comprehensive, conversational answer
2. Include specific quotes from transcripts (use quotation marks)
3. Mention episode names/numbers where information is found
4. Note speaker attribution (e.g., [Speaker A], [Speaker B])
5. If doing analysis, show your work using code execution
6. Reference previous answers when the question is a follow-up
"""

                # Create cached content with uploaded files and code execution tool
                self.cached_content = genai.caching.CachedContent.create(
                    model=self.model_name,
                    system_instruction=system_instruction,
                    contents=self.uploaded_files,
                    tools=['code_execution'],  # Include tools in cache
                    ttl=timedelta(hours=1),  # Cache for 1 hour
                )

                # Create model from cached content
                self.model = genai.GenerativeModel.from_cached_content(
                    cached_content=self.cached_content
                )

                # Initialize chat session for conversational mode
                self.chat_session = self.model.start_chat(history=[])

                print(f'✓ Context cached (expires in 1 hour)\n')

            except Exception as e:
                print(f'✗ Caching failed: {e}')
                print('Falling back to non-cached model...\n')
                # Fallback to regular model without caching
                # Build contents list with files
                contents = list(self.uploaded_files)
                self.model = genai.GenerativeModel(
                    model_name=self.model_name,
                    system_instruction=system_instruction,
                    tools=['code_execution']
                )
                # Initialize chat session even for non-cached mode
                self.chat_session = None  # Will be handled differently

        return len(self.uploaded_files) > 0

    def chat(self, query, stream=True):
        """Chat with the AI about transcripts, maintaining conversation context."""
        if not self.model:
            print('Error: Model not initialized. Please upload transcripts first.')
            return None

        try:
            generation_config = genai.GenerationConfig(
                temperature=0.2,  # Lower temperature for factual accuracy
                top_p=0.95,
                top_k=40,
                max_output_tokens=8192,
            )

            # Use chat session if available (cached mode)
            if self.chat_session:
                response_stream = self.chat_session.send_message(
                    query,
                    generation_config=generation_config,
                    stream=stream
                )
            else:
                # Non-cached mode: build conversation manually
                # Include previous conversation in context
                contents = list(self.uploaded_files)

                # Add conversation history
                for turn in self.conversation_history:
                    contents.append(turn['user'])
                    contents.append(turn['model'])

                # Add current query
                contents.append(query)

                response_stream = self.model.generate_content(
                    contents,
                    generation_config=generation_config,
                    stream=stream
                )

            # Handle streaming response
            if stream:
                full_text = []
                for chunk in response_stream:
                    if chunk.text:
                        print(chunk.text, end='', flush=True)
                        full_text.append(chunk.text)

                complete_response = ''.join(full_text)

                # Store in conversation history for non-cached mode
                if not self.chat_session and complete_response:
                    self.conversation_history.append({
                        'user': query,
                        'model': complete_response
                    })

                return complete_response
            else:
                # Non-streaming mode (fallback)
                # Check if response has valid content
                if not response_stream.candidates:
                    return 'Error: No response generated. The model may have blocked the request.'

                candidate = response_stream.candidates[0]

                # Check finish reason
                if candidate.finish_reason not in [0, 1]:  # 0=UNSPECIFIED, 1=STOP (normal)
                    finish_reasons = {
                        2: 'SAFETY - Content was blocked by safety filters',
                        3: 'RECITATION - Content was blocked due to recitation',
                        4: 'OTHER - Blocked for other reasons',
                        5: 'BLOCKLIST - Content matched blocklist',
                        6: 'PROHIBITED_CONTENT - Prohibited content detected',
                        7: 'SPII - Sensitive personally identifiable information detected'
                    }
                    reason = finish_reasons.get(candidate.finish_reason, f'Unknown reason code: {candidate.finish_reason}')
                    return f'Error: Response blocked - {reason}\n\nTry rephrasing your query or asking about specific topics.'

                # Store in conversation history for non-cached mode
                if not self.chat_session:
                    self.conversation_history.append({
                        'user': query,
                        'model': response_stream.text
                    })

                return response_stream.text

        except Exception as e:
            print(f'Error during chat: {e}')
            return None

    def reset_conversation(self):
        """Reset the conversation context."""
        if self.chat_session:
            # Restart chat session
            self.chat_session = self.model.start_chat(history=[])
        else:
            # Clear manual history
            self.conversation_history = []
        print('  ✓ Conversation context reset')

    def interactive_search(self):
        """Interactive chat loop with conversational context."""
        print('=' * 80)
        print('INTERACTIVE TRANSCRIPT CHAT')
        print('=' * 80)
        print(f'Loaded {len(self.transcripts)} episode transcript(s)')
        print(f'Using Gemini model: {self.model_name}')
        print(f'Mode: Conversational (maintains context across questions)')
        print(f'Enhanced features: Code execution + Context caching')
        if self.cached_content:
            print(f'Cache status: Active (faster queries!)')
        print('\nCommands:')
        print('  - Ask questions naturally - follow-ups will remember context')
        print('  - Type "list" to show all episodes')
        print('  - Type "stats" to show statistics')
        print('  - Type "reset" to clear conversation context')
        print('  - Type "quit" or "exit" to quit')
        print('  - Use ↑/↓ arrow keys to navigate input history')
        print('=' * 80)
        print()

        while True:
            try:
                query = input('\n💬 You: ').strip()

                if not query:
                    continue

                if query.lower() in ['quit', 'exit', 'q']:
                    print('\nGoodbye!')
                    self.save_history()
                    break

                if query.lower() == 'list':
                    self.list_episodes()
                    continue

                if query.lower() == 'stats':
                    self.show_statistics()
                    continue

                if query.lower() == 'reset':
                    self.reset_conversation()
                    continue

                # Chat with context (streaming)
                print(f'\n🤖 Assistant: ', end='', flush=True)
                result = self.chat(query, stream=True)

                # Result is already printed by streaming, just add newline
                if result:
                    print()  # Add newline after streaming completes
                else:
                    print('No response generated.')
                    print()

            except KeyboardInterrupt:
                print('\n\nGoodbye!')
                self.save_history()
                break
            except Exception as e:
                print(f'\nError: {e}')

    def list_episodes(self):
        """List all loaded episodes."""
        print('\n' + '=' * 80)
        print('LOADED EPISODES')
        print('=' * 80)
        for idx, transcript in enumerate(self.transcripts, 1):
            file_size_kb = transcript.get('file_size', 0) / 1024
            word_count = len(transcript.get('content', '').split())
            print(f'{idx:3d}. {transcript["filename"]}')
            print(f'      Size: {file_size_kb:.1f} KB | Words: {word_count:,}')
        print('=' * 80)

    def show_statistics(self):
        """Show statistics about loaded transcripts."""
        print('\n' + '=' * 80)
        print('TRANSCRIPT STATISTICS')
        print('=' * 80)

        total_episodes = len(self.transcripts)
        total_size = sum(t.get('file_size', 0) for t in self.transcripts)
        total_words = sum(len(t.get('content', '').split()) for t in self.transcripts)

        print(f'Total episodes:        {total_episodes}')
        print(f'Total size:            {total_size / (1024 * 1024):.2f} MB')
        print(f'Total words:           {total_words:,}')
        print(f'Average words/episode: {total_words // total_episodes if total_episodes else 0:,}')
        print('=' * 80)

    def cleanup(self, delete_files=False):
        """Optionally delete uploaded files from Gemini."""
        print('\nCleaning up...')

        # Delete uploaded files if requested
        if delete_files:
            print(f'Deleting {len(self.uploaded_files)} uploaded file(s)...')
            deleted_count = 0
            for uploaded_file in self.uploaded_files:
                try:
                    uploaded_file.delete()
                    print(f'  ✓ Deleted: {uploaded_file.display_name}')
                    deleted_count += 1
                except Exception as e:
                    print(f'  ✗ Error deleting {uploaded_file.display_name}: {e}')
            print(f'✓ Deleted {deleted_count}/{len(self.uploaded_files)} file(s)')
        else:
            # Note: Uploaded files are kept so they can be reused in future sessions
            # Cache expires automatically after 1 hour (TTL)
            print(f'  ℹ Keeping {len(self.uploaded_files)} uploaded file(s) for future reuse')
            if self.cached_content:
                print(f'  ℹ Cache will expire automatically in 1 hour')
            print(f'  ℹ Use --delete-transcripts to delete uploaded files')


def main():
    # Parse command line arguments
    parser = argparse.ArgumentParser(
        description='Interactive search through podcast transcriptions using Google Gemini.'
    )
    parser.add_argument(
        '--delete-transcripts',
        action='store_true',
        help='Delete all uploaded transcript files from Gemini on exit'
    )
    args = parser.parse_args()

    # Get API key from environment
    api_key = os.getenv('GOOGLE_API_KEY') or os.getenv('GEMINI_API_KEY')

    if not api_key:
        print('Error: GOOGLE_API_KEY or GEMINI_API_KEY environment variable not set.')
        print('\nTo set it:')
        print('  export GOOGLE_API_KEY="your-api-key-here"')
        print('\nGet your API key at: https://makersuite.google.com/app/apikey')
        sys.exit(1)

    # Setup paths
    transcripts_dir = Path('transcripts')

    if not transcripts_dir.exists():
        print(f'Error: {transcripts_dir} directory not found.')
        print('Please run transcribe_episodes.py first.')
        sys.exit(1)

    # Initialize searcher
    searcher = TranscriptSearcher(api_key)

    # Load transcripts
    if not searcher.load_transcripts(transcripts_dir):
        print('No transcripts found. Exiting.')
        sys.exit(1)

    # Upload to Gemini
    if not searcher.upload_transcripts_to_gemini():
        print('Failed to upload transcripts. Exiting.')
        sys.exit(1)

    try:
        # Start interactive search
        searcher.interactive_search()
    finally:
        # Cleanup (delete files if requested)
        searcher.cleanup(delete_files=args.delete_transcripts)


if __name__ == '__main__':
    main()
