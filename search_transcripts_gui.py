#!/usr/bin/env python3
"""
Tkinter GUI for interactive search through podcast transcriptions using Google Gemini File Search.
Uses File Search Tool for automatic RAG with grounding metadata and citations.
"""

import os
import sys
import argparse
import json
import logging
import tkinter as tk
from tkinter import scrolledtext, messagebox, ttk
from pathlib import Path
import threading
import time
import tempfile
from google import genai
from google.genai import types
from dotenv import load_dotenv
try:
    from transcriptchat.gemini_citation_scorer import GeminiCitationScorer
except ImportError:
    from gemini_citation_scorer import GeminiCitationScorer


class CitationBlock(tk.Frame):
    """Collapsible citation block widget that can be embedded in Text widget."""

    def __init__(self, parent, sources, debug=False, bg_color='#f3e5f5', target_width=None):
        """Initialize citation block.

        Args:
            parent: Parent widget (the Text widget)
            sources: Dict of citation sources {citation_num: {'name': ..., 'text': ..., 'citation_count': ...}}
            debug: Whether to show debug text snippets
            bg_color: Background color for the block
            target_width: Target width for the widget (from parent calculation)
        """
        super().__init__(parent, bg=bg_color, relief=tk.SOLID, borderwidth=1)

        self.sources = sources
        self.debug = debug
        self.expanded = False  # Collapsed by default
        self.target_width = target_width  # Store for label wrapping

        # Let the frame height be determined by its contents (we still control width explicitly)
        self.pack_propagate(True)

        # Header button with toggle
        self.header_btn = tk.Button(
            self,
            text=f'📚 SOURCES ({len(sources)}) ▶',  # Start with collapsed arrow
            command=self.toggle,
            font=('Arial', 14, 'bold'),
            bg='#e1bee7',
            fg='#4a148c',
            activebackground='#ce93d8',
            relief=tk.FLAT,
            cursor='hand2',
            anchor=tk.W,
            padx=10,
            pady=5
        )
        self.header_btn.pack(fill=tk.X, expand=True)

        # Content frame (collapsible) - initially hidden
        self.content_frame = tk.Frame(self, bg=bg_color)
        # Don't pack initially since we start collapsed

        # Populate citations (even though hidden, so they're ready when expanded)
        self._populate_citations()

        # Bind scroll events to propagate to parent (for trackpad scrolling)
        self._bind_scroll_events()

    def set_target_width(self, width):
        """Update our own width and all label wraplengths when parent resizes."""
        self.target_width = width
        self.config(width=width)

        # If citations aren't populated yet, nothing to do
        if not hasattr(self, "citation_widgets"):
            return

        label_wraplength = (self.target_width - 40) if self.target_width else 700
        reasoning_wraplength = (self.target_width - 60) if self.target_width else 680
        snippet_wraplength = (self.target_width - 60) if self.target_width else 680

        for info in self.citation_widgets.values():
            # Main citation label
            if "label" in info:
                info["label"].config(wraplength=label_wraplength)
            # Optional reasoning label
            if "reasoning" in info:
                info["reasoning"].config(wraplength=reasoning_wraplength)
            # Optional snippet label (debug mode)
            if "snippet" in info:
                info["snippet"].config(wraplength=snippet_wraplength)

    def _bind_scroll_events(self):
        """Bind scroll events to propagate to parent Text widget."""
        def on_mousewheel(event):
            """Forward scroll events to the parent Text widget so it handles
            platform-specific scrolling (including macOS trackpads)."""
            parent = self.master
            if hasattr(parent, "event_generate"):
                # Linux discrete wheel events
                if getattr(event, "num", None) in (4, 5):
                    parent.event_generate(f"<Button-{event.num}>")
                else:
                    # Windows/macOS use <MouseWheel> with delta
                    parent.event_generate("<MouseWheel>", delta=getattr(event, "delta", 0))
            return "break"  # Prevent event from propagating further

        # Bind to self and all children
        def bind_recursive(widget):
            widget.bind("<MouseWheel>", on_mousewheel)  # Windows/macOS
            widget.bind("<Button-4>", on_mousewheel)    # Linux scroll up
            widget.bind("<Button-5>", on_mousewheel)    # Linux scroll down
            for child in widget.winfo_children():
                bind_recursive(child)

        bind_recursive(self)


    def _populate_citations(self):
        """Populate the content frame with citation details."""
        # Store citation widgets for later updates
        self.citation_widgets = {}

        # Sort sources by impact score (if available), otherwise keep original order
        sorted_sources = sorted(
            self.sources.items(),
            key=lambda x: x[1].get('score', 0),
            reverse=True
        )

        for citation_idx, source_info in sorted_sources:
            # Citation entry frame
            entry_frame = tk.Frame(self.content_frame, bg='#ffffff', relief=tk.RAISED, borderwidth=1)
            entry_frame.pack(fill=tk.X, pady=3)

            # Citation number and name with scores
            count_str = f" (cited {source_info['citation_count']}x)" if source_info['citation_count'] > 1 else ""

            # Add LLM impact score if available
            impact_str = ""
            if source_info.get('score') is not None:
                score = source_info['score']
                impact_level = source_info.get('impact_level', '')
                impact_str = f" | Impact: {score}/100 ({impact_level})"
            elif source_info.get('relevance_score') is not None:
                # Fallback to API relevance score if LLM score not available yet
                score = source_info['relevance_score']
                impact_str = f" | Match: {score:.3f}"

            # Calculate wraplength based on target width
            label_wraplength = (self.target_width - 40) if self.target_width else 700

            citation_label = tk.Label(
                entry_frame,
                text=f"[{citation_idx}] {source_info['name']}{count_str}{impact_str}",
                font=('Arial', 12),
                bg='#ffffff',
                fg='#7b1fa2',
                anchor=tk.W,
                wraplength=label_wraplength,
                justify=tk.LEFT,
                padx=5,
                pady=3
            )
            citation_label.pack(fill=tk.X, expand=True)

            # Store reference for updates
            self.citation_widgets[citation_idx] = {
                'frame': entry_frame,
                'label': citation_label
            }

            # Show LLM reasoning if available
            if source_info.get('reasoning'):
                reasoning_wraplength = (self.target_width - 60) if self.target_width else 680

                reasoning_label = tk.Label(
                    entry_frame,
                    text=f'└─ {source_info["reasoning"]}',
                    font=('Arial', 10, 'italic'),
                    bg='#e8f5e9',
                    fg='#2e7d32',
                    anchor=tk.W,
                    wraplength=reasoning_wraplength,
                    justify=tk.LEFT,
                    padx=20,
                    pady=2
                )
                reasoning_label.pack(fill=tk.X, expand=True)
                self.citation_widgets[citation_idx]['reasoning'] = reasoning_label

            # Show text snippet in debug mode
            if self.debug and source_info.get('text'):
                snippet = source_info['text'][:200] + '...' if len(source_info['text']) > 200 else source_info['text']
                snippet_wraplength = (self.target_width - 60) if self.target_width else 680

                snippet_label = tk.Label(
                    entry_frame,
                    text=f'└─ "{snippet}"',
                    font=('Courier', 10, 'italic'),
                    bg='#f9fbe7',
                    fg='#827717',
                    anchor=tk.W,
                    wraplength=snippet_wraplength,
                    justify=tk.LEFT,
                    padx=20,
                    pady=2
                )
                snippet_label.pack(fill=tk.X, expand=True)
                self.citation_widgets[citation_idx]['snippet'] = snippet_label

    def update_with_scores(self, scored_sources):
        """Update citations with LLM impact scores and re-sort.

        Args:
            scored_sources: List of (citation_idx, result_dict) tuples sorted by score
        """
        # Update source info with scores
        for citation_idx, result in scored_sources:
            if citation_idx in self.sources:
                self.sources[citation_idx]['score'] = result['score']
                self.sources[citation_idx]['impact_level'] = result['impact_level']
                self.sources[citation_idx]['reasoning'] = result['reasoning']

        # Clear and rebuild display in sorted order
        for widget in self.content_frame.winfo_children():
            widget.destroy()

        # Rebuild with sorted sources
        self._populate_citations()

        # Re-bind scroll events to new widgets
        self._bind_scroll_events()

    def toggle(self):
        """Toggle citation visibility."""
        if self.expanded:
            # Collapse: just hide the content frame and show closed arrow
            self.content_frame.pack_forget()
            self.header_btn.config(text=f'📚 SOURCES ({len(self.sources)}) ▶')
            self.expanded = False
        else:
            # Expand: show content frame; let geometry naturally determine height
            self.content_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)
            self.header_btn.config(text=f'📚 SOURCES ({len(self.sources)}) ▼')
            self.expanded = True

            # Re-bind scroll events to ensure all widgets are covered
            self._bind_scroll_events()


class TranscriptSearcherGUI:
    """GUI wrapper for searching podcast transcripts using Gemini File Search Tool."""

    def __init__(self, api_key, model_name='gemini-2.5-flash', debug=False):
        """Initialize Gemini API with File Search Tool."""
        self.client = genai.Client(api_key=api_key)

        # Model and file search store
        self.api_key = api_key
        self.model_name = model_name
        self.file_search_store = None
        self.file_search_store_name = None
        self.transcripts = []
        self.debug = debug

        # Track uploaded files in the store
        self.uploaded_file_names = []

        # Map file URIs or IDs to display names for citation lookups
        self.file_uri_to_name = {}

        # Initialize citation scorer for impact analysis
        try:
            self.citation_scorer = GeminiCitationScorer(
                api_key=self.api_key,
                model='gemini-2.5-flash',
                max_workers=10  # Parallel scoring threads
            )
            logging.info('Citation impact scorer initialized')
        except Exception as e:
            logging.warning(f'Citation scorer not available: {e}')
            self.citation_scorer = None

        # Track current query and answer for citation scoring
        self.current_query = None
        self.current_answer = None

        # Conversation history for multi-turn context
        self.conversation_history = []

        # Store cache file path (will be set based on transcripts directory)
        self.store_cache_file = None

        # Default system instruction
        self.default_system_instruction = """You are a helpful assistant analyzing podcast transcripts.

When answering questions:
- Use specific quotes from the transcripts when relevant
- Cite episode names when referencing information
- Be concise and factual
- If information isn't in the transcripts, clearly state that
- When comparing or contrasting, highlight key differences
- Provide context about who said what and in which episode"""

        # Speaker persona from speaker.txt (if available)
        self.speaker_system_instruction = None

        # Checkbox to control whether to act as speaker (will be initialized when GUI is created)
        self.act_as_speaker_var = None

        # Input history for up/down arrow navigation
        self.input_history = []
        self.history_index = 0
        self.current_input = ''

        # Last used directory for folder picker (persisted across runs)
        self.last_directory = None

        # Track last AI response for copying
        self.last_ai_response_start = None
        self.last_ai_response_end = None

        # Track embedded citation widgets for dynamic resizing
        self.embedded_citation_widgets = []

        # GUI setup
        self.root = None
        self.conversation_display = None
        self.query_input = None
        self.status_label = None
        self.send_button = None

        # Episode list UI components
        self.episode_search_var = None
        self.episode_listbox = None
        self.episode_checkboxes = {}  # Maps episode index to checkbox var
        self.episode_frame = None
        self.sidebar_collapsed = False
        self.sidebar_frame = None
        self.sidebar_content = None
        self.collapse_button = None

        # Active metadata filter for episode selection (None = all episodes)
        self.active_metadata_filter = None

        # Color scheme - Light Mode
        self.colors = {
            'bg': '#ffffff',           # White background
            'user_bg': '#e3f2fd',      # Light blue for user messages
            'user_fg': '#0d47a1',      # Dark blue text for user
            'user_border': '#1976d2',  # Blue border for user
            'ai_bg': '#f1f8e9',        # Light green for AI messages
            'ai_fg': '#1b5e20',        # Dark green text for AI
            'ai_border': '#66bb6a',    # Green border for AI
            'system_bg': '#f5f5f5',    # Light gray for system messages
            'system_fg': '#424242',    # Dark gray text for system
            'header_bg': '#1976d2',    # Blue for headers
            'header_fg': '#ffffff',    # White text for headers
            'input_bg': '#ffffff',     # White input background
            'input_fg': '#000000',     # Black input text
            'status_ready': '#4caf50', # Green for ready
            'status_busy': '#ff9800',  # Orange for busy
            'sidebar_bg': '#fafafa',   # Very light gray for sidebar
            'sidebar_dark': '#e0e0e0', # Slightly darker for contrast
        }

        # Settings file path
        self.settings_file = Path.home() / '.transcript_search_gui_settings.json'

    def get_cache_file_path(self, transcripts_path):
        """Generate cache file path based on transcripts directory.

        Uses MD5 hash of absolute path to create unique cache filename per directory.
        This allows multiple directories to have separate caches automatically.

        Args:
            transcripts_path: Path to transcripts directory or file

        Returns:
            Path to cache file for this directory
        """
        import hashlib

        # Get absolute path for consistent hashing
        abs_path = str(Path(transcripts_path).resolve())

        # Generate short hash (first 12 chars of MD5)
        path_hash = hashlib.md5(abs_path.encode()).hexdigest()[:12]

        # Create cache filename with hash
        cache_filename = f'.transcript_search_cache_{path_hash}.json'
        cache_path = Path.home() / cache_filename

        logging.debug(f'get_cache_file_path: {abs_path} -> {cache_filename}')
        return cache_path

    def load_transcripts(self, transcripts_path):
        """Load transcript TXT file(s) from path (can be file or directory)."""
        logging.debug(f'load_transcripts: Starting load from {transcripts_path}')
        self.log_message(f'Loading transcripts from {transcripts_path}...', msg_type='system')

        # Set cache file path based on transcripts directory (for per-directory caching)
        self.store_cache_file = self.get_cache_file_path(transcripts_path)
        logging.info(f'load_transcripts: Using cache file: {self.store_cache_file.name}')

        # Check for custom system instruction in speaker.txt
        # Determine the directory to check (parent if file, itself if directory)
        check_dir = transcripts_path.parent if transcripts_path.is_file() else transcripts_path
        speaker_file = check_dir / 'speaker.txt'

        if speaker_file.exists():
            try:
                with open(speaker_file, 'r', encoding='utf-8') as f:
                    custom_prompt = f.read().strip()
                if custom_prompt:
                    self.speaker_system_instruction = custom_prompt
                    logging.info(f'load_transcripts: Loaded speaker persona from {speaker_file.name}')
                    self.log_message(f'✓ Loaded speaker persona from {speaker_file.name}', msg_type='system')
                else:
                    logging.warning(f'load_transcripts: {speaker_file.name} is empty')
                    self.speaker_system_instruction = None
            except Exception as e:
                logging.error(f'load_transcripts: Error reading {speaker_file.name}: {e}')
                self.speaker_system_instruction = None
        else:
            logging.info('load_transcripts: No speaker.txt found')
            self.speaker_system_instruction = None

        # Check if path is a file or directory
        if transcripts_path.is_file():
            # Single file mode
            if not transcripts_path.suffix == '.txt':
                logging.error(f'load_transcripts: File {transcripts_path} is not a .txt file')
                self.log_message(f'Error: {transcripts_path} is not a .txt file', msg_type='system')
                return False

            txt_files = [transcripts_path]
            logging.debug(f'load_transcripts: Single file mode - {transcripts_path.name}')
        else:
            # Directory mode
            txt_files = sorted(transcripts_path.glob('*.txt'))
            logging.debug(f'load_transcripts: Directory mode - Found {len(txt_files)} TXT files')

        if not txt_files:
            logging.warning(f'load_transcripts: No TXT files found in {transcripts_path}')
            self.log_message(f'No TXT transcript files found in {transcripts_path}', msg_type='system')
            return False

        for txt_file in txt_files:
            try:
                logging.debug(f'load_transcripts: Reading {txt_file.name}')
                # Extract key information
                transcript_info = {
                    'filename': txt_file.stem,
                    'file_path': str(txt_file),
                    'file_size': txt_file.stat().st_size
                }

                self.transcripts.append(transcript_info)
                logging.debug(f'load_transcripts: Loaded {txt_file.name} ({txt_file.stat().st_size} bytes)')

            except Exception as e:
                logging.error(f'load_transcripts: Error loading {txt_file.name}: {e}')
                self.log_message(f'  Warning: Error loading {txt_file.name}: {e}', msg_type='system')
                continue

        logging.info(f'load_transcripts: Successfully loaded {len(self.transcripts)} transcripts')
        self.log_message(f'✓ Loaded {len(self.transcripts)} transcript(s)', msg_type='system')
        self.log_message(f'📁 Cache: {self.store_cache_file.name}\n', msg_type='system')
        return len(self.transcripts) > 0

    def load_cached_store(self):
        """Load cached File Search store information."""
        try:
            if not self.store_cache_file.exists():
                logging.debug('load_cached_store: No cache file found')
                return None

            with open(self.store_cache_file, 'r') as f:
                cache = json.load(f)

            store_name = cache.get('store_name')
            uploaded_files = cache.get('uploaded_files', [])
            transcripts_path = cache.get('transcripts_path')
            file_uri_to_name = cache.get('file_uri_to_name', {})

            logging.debug(f'load_cached_store: Found cached store {store_name}')

            # Verify store still exists
            try:
                store = self.client.file_search_stores.get(name=store_name)
                logging.info(f'load_cached_store: Verified store exists: {store_name}')
                return {
                    'store_name': store_name,
                    'uploaded_files': uploaded_files,
                    'transcripts_path': transcripts_path,
                    'file_uri_to_name': file_uri_to_name
                }
            except Exception as e:
                logging.warning(f'load_cached_store: Cached store {store_name} no longer exists: {e}')
                # Delete invalid cache
                self.store_cache_file.unlink()
                return None

        except Exception as e:
            logging.error(f'load_cached_store: Error loading cache: {e}', exc_info=True)
            return None

    def _save_current_cache(self):
        """Helper method to save cache using current transcripts path."""
        if self.transcripts:
            first_file_path = Path(self.transcripts[0]['file_path'])
            # For single file mode, store the file path; for directory mode, store the directory
            if len(self.transcripts) == 1:
                transcripts_path = first_file_path
            else:
                transcripts_path = first_file_path.parent
            self.save_store_cache(transcripts_path)

    def save_store_cache(self, transcripts_path):
        """Save File Search store information to cache."""
        try:
            cache = {
                'store_name': self.file_search_store_name,
                'uploaded_files': self.uploaded_file_names,
                'transcripts_path': str(transcripts_path),
                'file_uri_to_name': self.file_uri_to_name
            }
            with open(self.store_cache_file, 'w') as f:
                json.dump(cache, f, indent=2)
            logging.info(f'save_store_cache: Saved cache for store {self.file_search_store_name}')
        except Exception as e:
            logging.error(f'save_store_cache: Error saving cache: {e}', exc_info=True)

    def _extract_episode_metadata(self, filename, index):
        """Extract metadata from episode filename for File Search filtering.

        Parses filenames like:
        - "001_Episode_Title" -> episode_number=1
        - "2024-01-15_Episode" -> publish_date=2024-01-15
        - "Episode Title" -> just episode_name

        Args:
            filename: The episode filename (without extension)
            index: The index in the transcripts list (0-based)

        Returns:
            List of metadata dicts with key/string_value or key/numeric_value
        """
        import re

        metadata = [
            {'key': 'episode_name', 'string_value': filename},
            {'key': 'episode_index', 'numeric_value': index}
        ]

        # Try to extract episode number from prefix (e.g., "001_", "1_", "EP01_")
        episode_num_match = re.match(r'^(?:EP)?(\d+)[_\-\s]', filename, re.IGNORECASE)
        if episode_num_match:
            episode_num = int(episode_num_match.group(1))
            metadata.append({'key': 'episode_number', 'numeric_value': episode_num})
            logging.debug(f'_extract_episode_metadata: Extracted episode_number={episode_num} from {filename}')

        # Try to extract date from prefix (e.g., "2024-01-15_", "20240115_")
        date_match = re.match(r'^(\d{4}[-_]?\d{2}[-_]?\d{2})[_\-\s]', filename)
        if date_match:
            date_str = date_match.group(1).replace('_', '-')
            # Normalize to YYYY-MM-DD format
            if len(date_str) == 8:  # 20240115 format
                date_str = f'{date_str[:4]}-{date_str[4:6]}-{date_str[6:8]}'
            metadata.append({'key': 'publish_date', 'string_value': date_str})
            logging.debug(f'_extract_episode_metadata: Extracted publish_date={date_str} from {filename}')

        return metadata

    def _build_metadata_filter(self, selected_indices):
        """Build a metadata_filter string for File Search from selected episode indices.

        Uses the episode_index metadata field to filter results to only selected episodes.
        Filter syntax follows google.aip.dev/160 list filter standards.

        Args:
            selected_indices: List of episode indices to include

        Returns:
            Filter string like 'episode_index=0 OR episode_index=1 OR episode_index=5'
            or None if all episodes are selected
        """
        if selected_indices is None or len(selected_indices) == len(self.transcripts):
            # All episodes selected, no filter needed
            return None

        if not selected_indices:
            logging.warning('_build_metadata_filter: No episodes selected, returning None')
            return None

        # Build OR filter for selected episode indices
        filter_parts = [f'episode_index={idx}' for idx in selected_indices]
        filter_str = ' OR '.join(filter_parts)

        logging.debug(f'_build_metadata_filter: Built filter for {len(selected_indices)} episodes: {filter_str[:100]}...')
        return filter_str

    def create_file_search_store(self):
        """Create a new File Search store for transcripts."""
        try:
            self.log_message('Creating File Search store...', msg_type='system')
            logging.debug('create_file_search_store: Creating new file search store')

            # Create store with descriptive name
            store_display_name = f'podcast-transcripts-{int(time.time())}'
            self.file_search_store = self.client.file_search_stores.create(
                config={'display_name': store_display_name}
            )
            self.file_search_store_name = self.file_search_store.name

            logging.info(f'create_file_search_store: Created store {self.file_search_store_name}')
            self.log_message(f'✓ Created File Search store: {store_display_name}', msg_type='system')
            return True

        except Exception as e:
            logging.error(f'create_file_search_store: Error creating store: {e}', exc_info=True)
            self.log_message(f'✗ Error creating File Search store: {e}', msg_type='system')
            return False

    def upload_transcripts_to_file_search(self, selected_indices=None):
        """Upload transcript files to File Search store."""
        if not self.file_search_store_name:
            if not self.create_file_search_store():
                return False

        # Determine which transcripts to upload
        if selected_indices is None:
            selected_indices = list(range(len(self.transcripts)))

        # Keep track of already uploaded files (from cache)
        already_uploaded = set(self.uploaded_file_names) if self.uploaded_file_names else set()

        # Filter out already uploaded files
        files_to_upload = []
        skipped_count = 0
        for idx in selected_indices:
            if idx >= len(self.transcripts):
                continue
            filename = self.transcripts[idx]['filename']
            if filename in already_uploaded:
                skipped_count += 1
                logging.debug(f'upload_transcripts_to_file_search: Skipping {filename} (already uploaded)')
            else:
                files_to_upload.append(idx)

        if skipped_count > 0:
            self.log_message(f'Skipping {skipped_count} already uploaded file(s)', msg_type='system')

        if not files_to_upload:
            self.log_message(f'All {len(selected_indices)} file(s) already uploaded', msg_type='system')
            return True

        self.log_message(f'Uploading {len(files_to_upload)} new transcript(s) to File Search store...', msg_type='system')
        logging.debug(f'upload_transcripts_to_file_search: Uploading {len(files_to_upload)} new files')

        upload_count = 0
        newly_uploaded = []

        for idx in files_to_upload:
            if idx >= len(self.transcripts):
                logging.warning(f'upload_transcripts_to_file_search: Index {idx} out of range')
                continue

            transcript = self.transcripts[idx]
            try:
                filename = transcript['filename']
                file_path = transcript['file_path']
                file_size_kb = transcript['file_size'] / 1024

                logging.debug(f'upload_transcripts_to_file_search: Uploading {filename}')

                # Read file content with proper UTF-8 encoding and error handling
                with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
                    content = f.read()

                # Write to temporary file with clean UTF-8 encoding
                with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', suffix='.txt', delete=False) as tmp_file:
                    tmp_file.write(content)
                    tmp_file_path = tmp_file.name

                try:
                    # Upload temporary file to File Search store with chunking config
                    operation = self.client.file_search_stores.upload_to_file_search_store(
                        file=tmp_file_path,
                        file_search_store_name=self.file_search_store_name,
                        config={
                            'display_name': filename,
                            'chunking_config': {
                                'white_space_config': {
                                    'max_tokens_per_chunk': 1000,  # Larger chunks for podcast transcripts (conversations need more context)
                                    'max_overlap_tokens': 150  # More overlap to preserve speaker transitions
                                }
                            },
                            'custom_metadata': self._extract_episode_metadata(filename, idx)
                        }
                    )
                finally:
                    # Clean up temporary file
                    try:
                        os.unlink(tmp_file_path)
                    except:
                        pass

                # Wait for upload to complete
                logging.debug(f'upload_transcripts_to_file_search: Waiting for {filename} import to complete')
                while not operation.done:
                    time.sleep(2)
                    operation = self.client.operations.get(operation)

                # Store mapping of file metadata to display name for citations
                # Try multiple possible locations for file URI/ID
                file_uri = None
                if hasattr(operation, 'metadata'):
                    metadata = operation.metadata
                    logging.debug(f'upload_transcripts_to_file_search: Operation metadata type: {type(metadata)}')
                    logging.debug(f'upload_transcripts_to_file_search: Operation metadata attributes: {dir(metadata)}')

                    # Try different metadata structures
                    if hasattr(metadata, 'file'):
                        file_obj = metadata.file
                        logging.debug(f'upload_transcripts_to_file_search: File object attributes: {dir(file_obj)}')
                        if hasattr(file_obj, 'name'):
                            file_uri = file_obj.name
                        elif hasattr(file_obj, 'uri'):
                            file_uri = file_obj.uri
                        elif hasattr(file_obj, 'resource_name'):
                            file_uri = file_obj.resource_name

                    # Try metadata.uri or metadata.name
                    if not file_uri:
                        if hasattr(metadata, 'uri'):
                            file_uri = metadata.uri
                        elif hasattr(metadata, 'name'):
                            file_uri = metadata.name
                        elif hasattr(metadata, 'resource_name'):
                            file_uri = metadata.resource_name

                # Try operation-level attributes
                if not file_uri:
                    if hasattr(operation, 'name'):
                        file_uri = operation.name
                    elif hasattr(operation, 'uri'):
                        file_uri = operation.uri

                if file_uri:
                    self.file_uri_to_name[file_uri] = filename
                    logging.info(f'upload_transcripts_to_file_search: Mapped {file_uri} -> {filename}')
                else:
                    logging.warning(f'upload_transcripts_to_file_search: Could not extract file URI for {filename}, citations may show default names')
                    logging.debug(f'upload_transcripts_to_file_search: Operation attributes: {dir(operation)}')

                newly_uploaded.append(filename)
                self.log_message(f'  ✓ Uploaded: {filename} ({file_size_kb:.1f} KB)', msg_type='system')
                upload_count += 1
                logging.info(f'upload_transcripts_to_file_search: Successfully uploaded {filename}')

                # Update uploaded files list and save cache after each successful upload
                self.uploaded_file_names = list(already_uploaded) + newly_uploaded
                self._save_current_cache()

            except Exception as e:
                logging.error(f'upload_transcripts_to_file_search: Error uploading {transcript["filename"]}: {e}', exc_info=True)
                self.log_message(f'  ✗ Error uploading {transcript["filename"]}: {e}', msg_type='system')
                continue

        # Update the full uploaded files list (keep already uploaded + add new ones)
        # Note: This is already done after each upload, but we update again for safety
        self.uploaded_file_names = list(already_uploaded) + newly_uploaded

        logging.info(f'upload_transcripts_to_file_search: Upload complete - {upload_count} new files uploaded, {len(self.uploaded_file_names)} total in store')
        if upload_count > 0:
            self.log_message(f'\n✓ Ready: {upload_count} new file(s) uploaded ({len(self.uploaded_file_names)} total in store)', msg_type='system')
        else:
            self.log_message(f'\n✓ Ready: No new uploads needed ({len(self.uploaded_file_names)} files in store)', msg_type='system')

        # Save cache one final time to reflect current state
        self._save_current_cache()

        return True

    def upload_selected_transcripts(self, selected_indices):
        """Upload only selected transcript files to File Search store."""
        return self.upload_transcripts_to_file_search(selected_indices)

    def chat(self, query):
        """Query File Search store and return response with citations."""
        logging.debug(f'chat: Received query: {query[:100]}...' if len(query) > 100 else f'chat: Received query: {query}')

        if not self.file_search_store_name:
            logging.error('chat: File Search store not initialized')
            self.log_message('Error: File Search store not initialized. Please upload transcripts first.', msg_type='system')
            return None

        try:
            logging.debug(f'chat: Querying File Search store {self.file_search_store_name}')

            # Add user query to conversation history
            self.conversation_history.append(query)
            logging.debug(f'chat: Conversation history now has {len(self.conversation_history)} turns')

            # Generate content with File Search tool using full conversation history
            # Log File Search configuration
            logging.debug(f'chat: File Search store: {self.file_search_store_name}')
            if hasattr(self, 'transcripts') and self.transcripts:
                logging.debug(f'chat: Loaded transcripts: {len(self.transcripts)}')
            if hasattr(self, 'uploaded_file_names') and self.uploaded_file_names:
                logging.debug(f'chat: Uploaded files to store: {len(self.uploaded_file_names)}')
            else:
                logging.warning(f'chat: No uploaded files tracked! Store may be empty')

            # Verify store exists and has files
            try:
                if self.file_search_store_name:
                    store = self.client.file_search_stores.get(name=self.file_search_store_name)
                    logging.debug(f'chat: Store verified: {store.name}')
                    if hasattr(store, 'file_count'):
                        logging.debug(f'chat: Store file count: {store.file_count}')
                else:
                    logging.error(f'chat: No file_search_store_name set!')
            except Exception as e:
                logging.error(f'chat: Could not verify store: {e}')

            # Tool call handling loop: model may return tool calls that need execution
            max_tool_iterations = 5  # Prevent infinite loops
            iteration = 0

            while iteration < max_tool_iterations:
                iteration += 1
                logging.debug(f'chat: Tool iteration {iteration}')
                logging.debug(f'chat: Conversation history length: {len(self.conversation_history)}')

                # Log the last user message for context
                if self.conversation_history:
                    last_msg = self.conversation_history[-1]
                    if hasattr(last_msg, 'parts') and last_msg.parts:
                        for part in last_msg.parts:
                            if hasattr(part, 'text') and part.text:
                                logging.debug(f'chat: Last message text preview: {part.text[:100]}...')
                            elif hasattr(part, 'function_response'):
                                logging.debug(f'chat: Last message contains function_response')

                # Determine which system instruction to use based on checkbox
                if self.act_as_speaker_var and self.act_as_speaker_var.get() and self.speaker_system_instruction:
                    system_instruction = self.speaker_system_instruction
                    logging.debug(f'chat: Using speaker persona for this query')
                else:
                    system_instruction = self.default_system_instruction
                    logging.debug(f'chat: Using default assistant mode for this query')

                response = self.client.models.generate_content(
                    model=self.model_name,
                    contents=self.conversation_history,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        tools=[
                            types.Tool(
                                file_search=types.FileSearch(
                                    file_search_store_names=[self.file_search_store_name],
                                    top_k=20,  # More chunks for comprehensive podcast search across episodes
                                    metadata_filter=self.active_metadata_filter  # Filter to selected episodes (None = all)
                                )
                            )
                        ],
                        temperature=0.2,  # Lower temperature for factual accuracy
                        top_p=0.95,
                        top_k=40,
                        max_output_tokens=8192,
                    )
                )

                # Log basic response info
                logging.debug(f'chat: Received response with {len(response.candidates) if response.candidates else 0} candidate(s)')

                # Check automatic function calling history
                if hasattr(response, 'automatic_function_calling_history'):
                    history = response.automatic_function_calling_history
                    if history:
                        logging.debug(f'chat: automatic_function_calling_history has {len(history)} entries')
                        for i, entry in enumerate(history):
                            logging.debug(f'chat:   History[{i}]: {entry}')
                    else:
                        logging.debug(f'chat: automatic_function_calling_history is empty')

                # Check for prompt feedback (safety blocks, etc.)
                if hasattr(response, 'prompt_feedback') and response.prompt_feedback:
                    logging.debug(f'chat: prompt_feedback: {response.prompt_feedback}')

                if response.candidates and len(response.candidates) > 0:
                    candidate = response.candidates[0]
                    if hasattr(candidate, 'finish_reason'):
                        logging.debug(f'chat: Finish reason: {candidate.finish_reason}')
                    if hasattr(candidate, 'grounding_metadata') and candidate.grounding_metadata:
                        logging.debug(f'chat: Response includes grounding metadata')
                        # Log grounding details
                        if hasattr(candidate.grounding_metadata, 'grounding_chunks'):
                            chunks = candidate.grounding_metadata.grounding_chunks
                            logging.debug(f'chat: Grounding chunks: {len(chunks) if chunks else 0}')
                    else:
                        logging.debug(f'chat: No grounding_metadata in response')

                # Check if response contains tool calls or code execution that needs handling
                if response.candidates and len(response.candidates) > 0:
                    candidate = response.candidates[0]

                    # Check for function calls or executable code that needs processing
                    needs_continuation = False
                    continuation_parts = []

                    if hasattr(candidate, 'content') and candidate.content and hasattr(candidate.content, 'parts'):
                        parts = candidate.content.parts

                        # Check if parts is None (can happen with some API responses)
                        if parts is None:
                            logging.warning(f'chat: Response candidate.content.parts is None')
                            logging.debug(f'chat: candidate.content type: {type(candidate.content)}')
                            logging.debug(f'chat: candidate.content repr: {repr(candidate.content)}')

                            # Log all non-private attributes of content
                            content_attrs = {attr: getattr(candidate.content, attr, None)
                                           for attr in dir(candidate.content)
                                           if not attr.startswith('_')}
                            logging.debug(f'chat: candidate.content attributes: {content_attrs}')

                            if hasattr(candidate, 'finish_reason'):
                                logging.debug(f'chat: finish_reason: {candidate.finish_reason}')

                            # Try to get text directly from content if available
                            if hasattr(candidate.content, 'text'):
                                logging.debug(f'chat: candidate.content.text exists: {candidate.content.text[:200] if candidate.content.text else "empty"}')

                            # Log the response structure in different ways
                            try:
                                import json
                                logging.debug(f'chat: Response type: {type(response)}')
                                logging.debug(f'chat: Response repr: {repr(response)[:500]}')
                                # Try different serialization methods
                                if hasattr(response, '__dict__'):
                                    logging.debug(f'chat: Response __dict__ keys: {list(response.__dict__.keys())}')
                            except Exception as e:
                                logging.debug(f'chat: Could not inspect response: {e}')
                        else:
                            # Log all parts for debugging
                            logging.debug(f'chat: Response has {len(parts)} part(s)')
                            for i, part in enumerate(parts):
                                part_type = None
                                part_details = {}

                                if hasattr(part, 'text') and part.text:
                                    part_type = 'text'
                                    part_details['text_length'] = len(part.text)
                                    part_details['text_preview'] = part.text[:100] if part.text else ''
                                elif hasattr(part, 'function_call') and part.function_call:
                                    part_type = 'function_call'
                                    part_details['name'] = part.function_call.name if hasattr(part.function_call, 'name') else 'unknown'
                                    if hasattr(part.function_call, 'args'):
                                        try:
                                            part_details['args'] = str(part.function_call.args)
                                        except:
                                            part_details['args'] = '<could not serialize>'
                                elif hasattr(part, 'executable_code') and part.executable_code:
                                    part_type = 'executable_code'
                                    part_details['code_length'] = len(part.executable_code.code) if hasattr(part.executable_code, 'code') else 0
                                elif hasattr(part, 'code_execution_result') and part.code_execution_result:
                                    part_type = 'code_execution_result'
                                    if hasattr(part.code_execution_result, 'outcome'):
                                        part_details['outcome'] = part.code_execution_result.outcome
                                elif hasattr(part, 'function_response') and part.function_response:
                                    part_type = 'function_response'
                                    part_details['name'] = part.function_response.name if hasattr(part.function_response, 'name') else 'unknown'
                                else:
                                    part_type = 'unknown'
                                    part_details['attributes'] = [attr for attr in dir(part) if not attr.startswith('_')]

                                logging.debug(f'chat:   Part {i}: {part_type} {part_details}')

                        # Only process parts if they exist
                        if parts:
                            for part in parts:
                                # Handle function calls (like file_search)
                                if hasattr(part, 'function_call') and part.function_call:
                                    function_call = part.function_call
                                    logging.info(f'chat: Function call detected: {function_call.name}')
                                    logging.debug(f'chat: Function args: {function_call.args}')

                                    # File Search is handled automatically by the API
                                    # We just need to send back a function response to continue the conversation
                                    needs_continuation = True

                                    # Create a function response (empty since File Search is auto-handled)
                                    continuation_parts.append(types.Part(
                                        function_response=types.FunctionResponse(
                                            name=function_call.name,
                                            response={'result': 'Function handled by API'}
                                        )
                                    ))

                                # Handle executable code (code execution tool)
                                elif hasattr(part, 'executable_code') and part.executable_code:
                                    logging.info(f'chat: Executable code detected')
                                    logging.debug(f'chat: Code: {part.executable_code.code[:200]}...')

                                    # Code execution is handled by the API automatically
                                    # The next response should contain the execution result
                                    needs_continuation = True

                                # Handle code execution results
                                elif hasattr(part, 'code_execution_result') and part.code_execution_result:
                                    logging.info(f'chat: Code execution result received')
                                    # Results are already in the response, no need to continue
                                    pass

                    # If we need to continue the conversation with tool/code responses
                    if needs_continuation and continuation_parts:
                        logging.debug(f'chat: Sending {len(continuation_parts)} continuation part(s) to model')
                        self.conversation_history.append(continuation_parts)
                        continue

                # No more tool calls/code execution needed, we have the final response
                logging.debug(f'chat: Processing final response')
                break

            # Extract response text (filter out code execution and tool parts, only get thought/text)
            complete_response = ''

            if response.candidates and len(response.candidates) > 0:
                candidate = response.candidates[0]
                if hasattr(candidate, 'content') and candidate.content and hasattr(candidate.content, 'parts'):
                    parts = candidate.content.parts

                    # Check if parts is None
                    if parts is None:
                        logging.warning(f'chat: Response candidate.content.parts is None in final response extraction')
                        logging.debug(f'chat: candidate type: {type(candidate)}')
                        logging.debug(f'chat: candidate.content type: {type(candidate.content)}')

                        # Log all attributes of candidate.content
                        content_attrs = {attr: getattr(candidate.content, attr, None)
                                       for attr in dir(candidate.content)
                                       if not attr.startswith('_')}
                        logging.debug(f'chat: candidate.content attributes: {content_attrs}')

                        # Check if there's text directly on content
                        if hasattr(candidate.content, 'text') and candidate.content.text:
                            logging.info(f'chat: Found text directly on candidate.content (length: {len(candidate.content.text)})')
                            complete_response = candidate.content.text

                        # Check other possible text locations
                        if hasattr(candidate, 'text') and candidate.text:
                            logging.info(f'chat: Found text directly on candidate (length: {len(candidate.text)})')
                            complete_response = candidate.text
                    else:
                        # Extract only text parts (skip code execution, function calls, etc.)
                        text_parts = []
                        for part in parts:
                            # Get text content (the actual response)
                            if hasattr(part, 'text') and part.text:
                                text_parts.append(part.text)

                            # Log other part types for debugging
                            elif hasattr(part, 'executable_code'):
                                logging.debug(f'chat: Skipping executable_code part in final response')
                            elif hasattr(part, 'code_execution_result'):
                                logging.debug(f'chat: Skipping code_execution_result part in final response')
                            elif hasattr(part, 'function_call'):
                                logging.debug(f'chat: Skipping function_call part in final response')
                            elif hasattr(part, 'function_response'):
                                logging.debug(f'chat: Skipping function_response part in final response')

                        complete_response = '\n'.join(text_parts).strip()

            if not complete_response:
                logging.warning('chat: No response text generated')

                # Build detailed error message for user
                error_msg = '⚠️  No response generated.\n\n'
                error_details = []

                # Diagnostic logging to understand why
                logging.debug(f'chat: Candidates present: {bool(response.candidates)}')
                if response.candidates:
                    candidate = response.candidates[0]
                    finish_reason = candidate.finish_reason if hasattr(candidate, "finish_reason") else None
                    logging.debug(f'chat: Finish reason: {finish_reason}')

                    # Check safety ratings
                    if hasattr(candidate, 'safety_ratings') and candidate.safety_ratings:
                        logging.debug(f'chat: Safety ratings: {candidate.safety_ratings}')
                        error_details.append('🛡️  Safety filters may have blocked the response.')
                        error_details.append('Try rephrasing your question.')

                    # Check content parts
                    logging.debug(f'chat: Has content: {hasattr(candidate, "content")}')
                    if hasattr(candidate, 'content') and candidate.content:
                        parts = getattr(candidate.content, 'parts', None)
                        num_parts = len(parts) if parts else 0
                        logging.debug(f'chat: Content parts: {num_parts}')
                        if parts:
                            for i, part in enumerate(parts):
                                logging.debug(f'chat: Part {i}: {type(part).__name__}')

                        # Empty content means no relevant sources found
                        if num_parts == 0:
                            error_details.append('📚 No relevant information found in the transcripts.')
                            error_details.append('Try:')
                            error_details.append('  • Using different keywords')
                            error_details.append('  • Asking a broader question')
                            error_details.append('  • Checking if the topic is covered in your transcripts')
                    else:
                        error_details.append('❌ API returned an empty response.')
                        error_details.append('This could be a temporary API issue. Please try again.')
                else:
                    error_details.append('❌ API returned no candidates.')
                    error_details.append('This could be a temporary API issue. Please try again.')

                # Combine error message
                if error_details:
                    error_msg += '\n'.join(error_details)
                else:
                    error_msg += 'Please try again or rephrase your question.'

                logging.error(f'chat: {error_msg.replace(chr(10), " ")}')
                self.root.after(0, lambda msg=error_msg: self.append_to_conversation(msg, msg_type='system', newline=True))
                return None

            logging.info(f'chat: Response complete ({len(complete_response)} chars)')

            # Store query and answer for citation scoring
            self.current_query = query
            self.current_answer = complete_response

            # Add AI response to conversation history
            self.conversation_history.append(complete_response)
            logging.debug(f'chat: Added AI response to history, now {len(self.conversation_history)} turns')

            # Display response text (streaming simulation for UI consistency)
            self.root.after(0, lambda: self.append_to_conversation(complete_response, msg_type='ai', newline=False))

            # Process and display citations with impact scoring
            if hasattr(response.candidates[0], 'grounding_metadata') and response.candidates[0].grounding_metadata:
                logging.debug('chat: Processing grounding metadata for citations')
                self.process_and_display_citations(
                    grounding_metadata=response.candidates[0].grounding_metadata,
                    response_text=complete_response,
                    query_text=query
                )
            else:
                logging.debug('chat: No grounding metadata available')

            return complete_response

        except Exception as e:
            logging.error(f'chat: Error during chat: {e}', exc_info=True)
            self.log_message(f'Error during chat: {e}', msg_type='system')
            return None

    def process_and_display_citations(self, grounding_metadata, response_text, query_text=None, min_citations=1):
        """Process grounding metadata and display citations with impact scoring.

        Args:
            grounding_metadata: The grounding metadata from the API response
            response_text: The generated answer text
            query_text: The original user query (for impact scoring)
            min_citations: Minimum number of times a chunk must be cited to be shown (default: 1)
                          Set to 0 to show all retrieved chunks even if unused
                          Set to 2+ to show only heavily-cited sources
        """
        try:
            logging.debug('process_and_display_citations: Starting citation processing')

            # Debug: Print full metadata structure
            logging.debug(f'process_and_display_citations: Full metadata type: {type(grounding_metadata)}')
            logging.debug(f'process_and_display_citations: Metadata attributes: {dir(grounding_metadata)}')

            # Try to get retrieval_metadata if available
            if hasattr(grounding_metadata, 'retrieval_metadata'):
                logging.debug(f'process_and_display_citations: Found retrieval_metadata')
                retrieval_metadata = grounding_metadata.retrieval_metadata
                logging.debug(f'process_and_display_citations: Retrieval metadata type: {type(retrieval_metadata)}')
                logging.debug(f'process_and_display_citations: Retrieval metadata: {retrieval_metadata}')

            # Extract grounding chunks and supports (handle both missing attributes and None values)
            grounding_chunks = grounding_metadata.grounding_chunks if hasattr(grounding_metadata, 'grounding_chunks') and grounding_metadata.grounding_chunks else []
            grounding_supports = grounding_metadata.grounding_supports if hasattr(grounding_metadata, 'grounding_supports') and grounding_metadata.grounding_supports else []

            if not grounding_chunks:
                logging.debug('process_and_display_citations: No grounding chunks found')
                return

            # Count how many times each chunk is cited in the response
            from collections import Counter
            chunk_citation_counts = Counter()
            for support in grounding_supports:
                if hasattr(support, 'grounding_chunk_indices'):
                    for chunk_idx in support.grounding_chunk_indices:
                        chunk_citation_counts[chunk_idx] += 1

            logging.debug(f'process_and_display_citations: Chunk citation counts: {dict(chunk_citation_counts)}')
            logging.debug(f'process_and_display_citations: Filtering for min_citations >= {min_citations}')

            # Build sources legend (filtered by citation count)
            sources = {}
            citation_num = 1  # Separate counter for citation numbers (only counts displayed sources)

            for chunk_idx, chunk in enumerate(grounding_chunks):
                # Get citation count for this chunk (0-indexed in the API)
                citation_count = chunk_citation_counts.get(chunk_idx, 0)

                # Extract relevance/similarity score if available
                relevance_score = None
                if hasattr(chunk, 'retrieved_context'):
                    rc = chunk.retrieved_context
                    # Check for score fields
                    if hasattr(rc, 'score'):
                        relevance_score = rc.score
                    elif hasattr(rc, 'relevance_score'):
                        relevance_score = rc.relevance_score
                    elif hasattr(rc, 'similarity_score'):
                        relevance_score = rc.similarity_score

                # Log chunk metadata for debugging
                if chunk_idx < 3:  # Only log first 3 to avoid spam
                    logging.debug(f'process_and_display_citations: Chunk {chunk_idx} attributes: {[attr for attr in dir(chunk) if not attr.startswith("_")]}')
                    if hasattr(chunk, 'retrieved_context'):
                        logging.debug(f'process_and_display_citations: Chunk {chunk_idx} retrieved_context attributes: {[attr for attr in dir(chunk.retrieved_context) if not attr.startswith("_")]}')
                    logging.debug(f'process_and_display_citations: Chunk {chunk_idx} - citations: {citation_count}, relevance: {relevance_score}')

                # Skip chunks that don't meet minimum citation threshold
                if citation_count < min_citations:
                    logging.debug(f'process_and_display_citations: Skipping chunk {chunk_idx} (citations: {citation_count} < {min_citations})')
                    continue

                file_name = f'Document {citation_num}'  # Default fallback

                # First, try the retrieved_context.title field (most reliable for File Search)
                if hasattr(chunk, 'retrieved_context'):
                    rc = chunk.retrieved_context
                    if hasattr(rc, 'title') and rc.title:
                        file_name = rc.title
                        logging.debug(f'process_and_display_citations: Found filename in retrieved_context.title: {file_name}')

                # If still not found, try legacy metadata paths
                if file_name == f'Document {citation_num}' and hasattr(chunk, 'chunk_metadata'):
                    chunk_metadata = chunk.chunk_metadata

                    # Extract file URI/ID first - try multiple fields
                    if hasattr(chunk_metadata, 'document_metadata'):
                        doc_metadata = chunk_metadata.document_metadata

                        # Debug: Log all available fields in document_metadata
                        logging.debug(f'process_and_display_citations: Chunk {idx} document_metadata fields:')
                        for attr in dir(doc_metadata):
                            if not attr.startswith('_'):
                                value = getattr(doc_metadata, attr, None)
                                if value and not callable(value):
                                    logging.debug(f'  {attr}: {value}')

                        if hasattr(doc_metadata, 'uri') and doc_metadata.uri:
                            file_uri = doc_metadata.uri
                            logging.debug(f'process_and_display_citations: Extracted URI from uri field: {file_uri}')
                        elif hasattr(doc_metadata, 'name') and doc_metadata.name:
                            file_uri = doc_metadata.name
                            logging.debug(f'process_and_display_citations: Extracted URI from name field: {file_uri}')
                        elif hasattr(doc_metadata, 'resource_name') and doc_metadata.resource_name:
                            file_uri = doc_metadata.resource_name
                            logging.debug(f'process_and_display_citations: Extracted URI from resource_name field: {file_uri}')

                    # Check our local mapping first
                    if file_uri:
                        logging.debug(f'process_and_display_citations: Checking mapping for URI: {file_uri}')
                        logging.debug(f'process_and_display_citations: Available mappings: {list(self.file_uri_to_name.keys())[:3]}...')

                    if file_uri and file_uri in self.file_uri_to_name:
                        file_name = self.file_uri_to_name[file_uri]
                        logging.debug(f'process_and_display_citations: Found from mapping: {file_uri} -> {file_name}')
                    else:
                        # Try document_metadata.display_name
                        if hasattr(chunk_metadata, 'document_metadata'):
                            doc_metadata = chunk_metadata.document_metadata
                            if hasattr(doc_metadata, 'display_name') and doc_metadata.display_name:
                                file_name = doc_metadata.display_name
                                logging.debug(f'process_and_display_citations: Found display_name: {file_name}')
                            elif hasattr(doc_metadata, 'title') and doc_metadata.title:
                                file_name = doc_metadata.title
                                logging.debug(f'process_and_display_citations: Found title: {file_name}')
                            elif hasattr(doc_metadata, 'name') and doc_metadata.name and not file_uri:
                                # Only use name as file_name if we didn't already use it for URI
                                file_name = doc_metadata.name
                                logging.debug(f'process_and_display_citations: Found name: {file_name}')

                        # Try source field
                        if file_name.startswith('Document ') and hasattr(chunk_metadata, 'source') and chunk_metadata.source:
                            file_name = chunk_metadata.source
                            logging.debug(f'process_and_display_citations: Found source: {file_name}')

                        # Try display_name at chunk_metadata level
                        if file_name.startswith('Document ') and hasattr(chunk_metadata, 'display_name') and chunk_metadata.display_name:
                            file_name = chunk_metadata.display_name
                            logging.debug(f'process_and_display_citations: Found chunk_metadata.display_name: {file_name}')

                        # Try title at chunk_metadata level
                        if file_name.startswith('Document ') and hasattr(chunk_metadata, 'title') and chunk_metadata.title:
                            file_name = chunk_metadata.title
                            logging.debug(f'process_and_display_citations: Found chunk_metadata.title: {file_name}')

                # Try at chunk level
                if file_name.startswith('Document '):
                    if hasattr(chunk, 'display_name') and chunk.display_name:
                        file_name = chunk.display_name
                        logging.debug(f'process_and_display_citations: Found chunk.display_name: {file_name}')
                    elif hasattr(chunk, 'title') and chunk.title:
                        file_name = chunk.title
                        logging.debug(f'process_and_display_citations: Found chunk.title: {file_name}')
                    elif hasattr(chunk, 'name') and chunk.name:
                        file_name = chunk.name
                        logging.debug(f'process_and_display_citations: Found chunk.name: {file_name}')

                # Log what we got for debugging
                if file_name == f'Document {citation_num}':
                    logging.warning(f'process_and_display_citations: Could not find name for chunk {chunk_idx}, using default')
                    logging.debug(f'process_and_display_citations: Chunk {chunk_idx} attributes: {dir(chunk)}')
                    if hasattr(chunk, 'chunk_metadata'):
                        logging.debug(f'process_and_display_citations: Chunk metadata attributes: {dir(chunk.chunk_metadata)}')
                        if hasattr(chunk.chunk_metadata, 'document_metadata'):
                            logging.debug(f'process_and_display_citations: Document metadata attributes: {dir(chunk.chunk_metadata.document_metadata)}')
                            doc_meta = chunk.chunk_metadata.document_metadata
                            logging.debug(f'process_and_display_citations: URI candidates: uri={getattr(doc_meta, "uri", None)}, name={getattr(doc_meta, "name", None)}, resource_name={getattr(doc_meta, "resource_name", None)}')

                # Extract text content from chunk - check multiple possible locations
                chunk_text = ''
                text_source = None

                if hasattr(chunk, 'text') and chunk.text:
                    chunk_text = chunk.text
                    text_source = 'chunk.text'
                elif hasattr(chunk, 'content') and chunk.content:
                    chunk_text = chunk.content
                    text_source = 'chunk.content'
                elif hasattr(chunk, 'retrieved_context'):
                    rc = chunk.retrieved_context
                    if hasattr(rc, 'text') and rc.text:
                        chunk_text = rc.text
                        text_source = 'retrieved_context.text'
                    elif hasattr(rc, 'content') and rc.content:
                        chunk_text = rc.content
                        text_source = 'retrieved_context.content'

                # Debug logging for text extraction
                if chunk_text:
                    logging.debug(f'process_and_display_citations: Chunk {chunk_idx} extracted {len(chunk_text)} chars from {text_source}')
                    logging.debug(f'process_and_display_citations: Chunk {chunk_idx} text preview: {chunk_text[:150]}...')
                else:
                    logging.warning(f'process_and_display_citations: Chunk {chunk_idx} has NO TEXT CONTENT')
                    logging.debug(f'process_and_display_citations: Chunk {chunk_idx} available attributes: {[attr for attr in dir(chunk) if not attr.startswith("_")]}')
                    if hasattr(chunk, 'retrieved_context'):
                        rc_attrs = [attr for attr in dir(chunk.retrieved_context) if not attr.startswith("_")]
                        logging.debug(f'process_and_display_citations: retrieved_context attributes: {rc_attrs}')
                        # Log values of key attributes
                        for attr in ['text', 'content', 'uri', 'title']:
                            if hasattr(chunk.retrieved_context, attr):
                                val = getattr(chunk.retrieved_context, attr)
                                logging.debug(f'process_and_display_citations:   retrieved_context.{attr} = {repr(val)[:200]}')

                # Store source info with citation count and relevance score
                sources[citation_num] = {
                    'name': file_name,
                    'text': chunk_text,
                    'citation_count': citation_count,
                    'relevance_score': relevance_score
                }

                # Increment citation number for next displayed source
                citation_num += 1

            # Log filtering statistics
            total_retrieved = len(grounding_chunks)
            sources_shown = len(sources)
            filtered_out = total_retrieved - sources_shown
            logging.info(f'process_and_display_citations: Displayed {sources_shown}/{total_retrieved} source(s) (filtered out {filtered_out} with <{min_citations} citations)')

            # Display sources only after LLM ranking completes
            if sources:
                # Start async LLM impact scoring to sort and score sources
                if self.citation_scorer and query_text and response_text:
                    logging.info('process_and_display_citations: Starting LLM impact scoring before displaying sources')

                    # Show loading indicator
                    def show_loading():
                        self.conversation_display.config(state='normal')
                        self.conversation_display.insert(tk.END, '\n🔄 Analyzing source relevance...')
                        self.conversation_display.config(state='disabled')
                        self.conversation_display.see(tk.END)

                    self.root.after(0, show_loading)

                    # Score sources and display widget when complete
                    self.score_sources_and_display_widget(query_text, response_text, sources)
                else:
                    # No scorer available, display immediately without scoring
                    logging.warning('process_and_display_citations: No citation scorer available, displaying sources without LLM ranking')
                    self.display_citation_widget(sources)

            logging.info(f'process_and_display_citations: Displayed {len(sources)} source(s)')

        except Exception as e:
            logging.error(f'process_and_display_citations: Error processing citations: {e}', exc_info=True)

    def display_citation_widget(self, sources, replace_loading=False):
        """Display citation widget with sources.

        Args:
            sources: Dict of sources to display
            replace_loading: If True, remove loading message before displaying
        """
        def embed_widget():
            # Temporarily enable for insertion
            self.conversation_display.config(state='normal')

            # Remove loading message if present (and its preceding newline)
            if replace_loading:
                # Find and delete the loading message
                content = self.conversation_display.get('1.0', 'end')
                loading_msg = '🔄 Analyzing source relevance...'
                if loading_msg in content:
                    # Find the position and delete it along with preceding newline
                    idx = content.rfind(loading_msg)
                    if idx != -1:
                        # Also delete the newline before the message
                        start_idx = max(0, idx - 1)  # Include preceding newline
                        lines_before = content[:start_idx].count('\n')
                        line_start = content[:start_idx].rfind('\n') + 1
                        char_pos = start_idx - line_start

                        # Delete from before newline to end of message
                        start_pos = f'{lines_before + 1}.{char_pos}'
                        end_pos = f'{lines_before + 2}.end'  # Next line
                        self.conversation_display.delete(start_pos, end_pos)
            else:
                # Add spacing before citations if not replacing loading message
                self.conversation_display.insert(tk.END, '\n')

            # Calculate width to fill text area (account for padding and scrollbar)
            text_widget_width = self.conversation_display.winfo_width()
            # Use fallback width if widget not yet rendered (winfo_width returns 1)
            if text_widget_width <= 1:
                text_widget_width = 1000  # Reasonable fallback
            # Subtract padding (20px on each side) and scrollbar width (~20px)
            citation_width = text_widget_width - 60

            # Create and embed the citation block widget with target width
            citation_widget = CitationBlock(
                self.conversation_display,
                sources=sources,
                debug=self.debug,
                target_width=citation_width  # Pass width for proper text wrapping
            )

            # Set initial widget width to fill available space and minimum height
            citation_widget.config(width=citation_width, height=50)  # Minimum height for header

            # Track widget for dynamic resizing
            self.embedded_citation_widgets.append(citation_widget)

            # Bind to text widget resize (only once for all widgets)
            if not hasattr(self, '_citation_resize_bound'):
                def update_all_citation_widths(event=None):
                    new_width = self.conversation_display.winfo_width()
                    if new_width > 1:  # Valid width
                        adjusted_width = new_width - 60
                        for widget in list(self.embedded_citation_widgets):
                            try:
                                if hasattr(widget, "set_target_width"):
                                    widget.set_target_width(adjusted_width)
                                else:
                                    widget.config(width=adjusted_width)
                            except tk.TclError:
                                # Widget destroyed, remove from list
                                self.embedded_citation_widgets.remove(widget)

                self.conversation_display.bind('<Configure>', update_all_citation_widths, add='+')
                self._citation_resize_bound = True

            # Embed with stretch to fill width
            self.conversation_display.window_create(tk.END, window=citation_widget, stretch=True)

            # Add separator line immediately after citations
            self.conversation_display.insert(tk.END, '\n')
            separator_start = self.conversation_display.index(tk.END)
            self.conversation_display.insert(tk.END, '─' * 80 + '\n')
            separator_end = self.conversation_display.index(tk.END)
            self.conversation_display.tag_add('separator', separator_start, separator_end)
            self.conversation_display.see(tk.END)

            # Disable again to make read-only
            self.conversation_display.config(state='disabled')

        self.root.after(0, embed_widget)

    def score_sources_and_display_widget(self, query, answer, sources):
        """Score sources with LLM and display widget when complete.

        Args:
            query: User query
            answer: AI response
            sources: Dict of sources {idx: {name, text, citation_count, ...}}
        """
        # Prepare source list for scoring
        source_list = []
        idx_to_key = {}  # Map scoring index to sources dict key

        for key, source_info in sources.items():
            idx_to_key[len(source_list)] = key
            source_list.append({
                'title': source_info['name'],
                'text': source_info['text']
            })

        logging.info(f'score_sources_and_display_widget: Starting LLM scoring for {len(source_list)} sources')

        # Track completed scores
        completed_scores = []

        def update_source_score(result):
            """Callback called when each score completes."""
            source_key = idx_to_key[result['index']]

            # Update source info
            sources[source_key]['score'] = result['score']
            sources[source_key]['impact_level'] = result['impact_level']
            sources[source_key]['reasoning'] = result['reasoning']

            # Store for final display
            completed_scores.append((source_key, result))

            logging.info(f'score_sources_and_display_widget: [{source_key}] {sources[source_key]["name"][:40]}: {result["score"]}/100 ({result["impact_level"]})')

        def score_thread():
            """Background thread for scoring."""
            try:
                self.citation_scorer.score_sources_async(
                    query=query,
                    answer=answer,
                    sources=source_list,
                    callback=update_source_score
                )

                # All scoring complete - sort by impact score
                completed_scores.sort(key=lambda x: x[1]['score'], reverse=True)

                # Filter out very low scores (< 10)
                filtered_scores = [(idx, result) for idx, result in completed_scores if result['score'] >= 10]

                logging.info(f'score_sources_and_display_widget: Completed scoring. Kept {len(filtered_scores)}/{len(completed_scores)} sources (score >= 10)')

                # Create sorted sources dict with scores
                sorted_sources = {}
                for new_idx, (old_idx, result) in enumerate(filtered_scores, start=1):
                    sorted_sources[new_idx] = sources[old_idx].copy()
                    # Scores already added by callback

                # Display widget with sorted sources on main thread
                def display_widget():
                    self.display_citation_widget(sorted_sources, replace_loading=True)
                    logging.info(f'score_sources_and_display_widget: Displayed widget with {len(sorted_sources)} sorted sources')

                self.root.after(0, display_widget)

            except Exception as e:
                logging.error(f'score_sources_and_display_widget: Error: {e}', exc_info=True)

        # Start scoring in background thread
        thread = threading.Thread(target=score_thread, daemon=True)
        thread.start()

    def score_sources_async(self, query, answer, sources):
        """Score sources asynchronously and update display as results arrive."""

        # Prepare source list for scoring
        source_list = []
        idx_to_key = {}  # Map scoring index to sources dict key

        for key, source_info in sources.items():
            idx_to_key[len(source_list)] = key
            source_list.append({
                'title': source_info['name'],
                'text': source_info['text']
            })

        logging.info(f'score_sources_async: Starting impact analysis for {len(source_list)} sources')

        # Debug: Log source text lengths
        for idx, source in enumerate(source_list):
            text_len = len(source.get('text', ''))
            title = source.get('title', 'Unknown')[:50]
            if text_len == 0:
                logging.warning(f'score_sources_async: Source [{idx}] "{title}" has EMPTY text!')
            else:
                logging.debug(f'score_sources_async: Source [{idx}] "{title}" has {text_len} chars of text')
                logging.debug(f'score_sources_async: Source [{idx}] text preview: {source.get("text", "")[:100]}...')

        # Track completed scores
        completed_scores = []

        def update_source_score(result):
            """Callback called when each score completes."""
            source_key = idx_to_key[result['index']]

            # Update source info
            sources[source_key]['score'] = result['score']
            sources[source_key]['impact_level'] = result['impact_level']
            sources[source_key]['reasoning'] = result['reasoning']

            # Store for final display
            completed_scores.append((source_key, result))

            logging.info(f'score_sources_async: [{source_key}] {sources[source_key]["name"][:40]}: {result["score"]}/100 ({result["impact_level"]})')

        def score_thread():
            """Background thread for scoring."""
            try:
                self.citation_scorer.score_sources_async(
                    query=query,
                    answer=answer,
                    sources=source_list,
                    callback=update_source_score
                )

                # All scoring complete - now display results
                self.root.after(0, lambda: self.append_to_conversation('📚 SOURCES (Impact Analysis):', msg_type='citation_header', newline=True))

                # Sort by score (descending) - highest impact sources first
                completed_scores.sort(key=lambda x: x[1]['score'], reverse=True)

                # Filter and display sources with score > 10
                displayed_count = 0
                filtered_count = 0
                for source_key, result in completed_scores:
                    if result['score'] <= 10:
                        filtered_count += 1
                        logging.debug(f'score_sources_async: Skipping [{source_key}] with score {result["score"]}/100 (Minimal)')
                        continue

                    # Display score in GUI
                    count_str = f" (cited {sources[source_key]['citation_count']}x)" if sources[source_key]['citation_count'] > 1 else ""
                    score_msg = f"[{source_key}] {sources[source_key]['name'][:60]}{count_str}\n    → {result['score']}/100 ({result['impact_level']}) - {result['reasoning']}"

                    # Add excerpt if available
                    if result.get('excerpt') and result['excerpt'] != 'N/A':
                        excerpt_preview = result['excerpt'][:200] + '...' if len(result['excerpt']) > 200 else result['excerpt']
                        score_msg += f"\n    📄 \"{excerpt_preview}\""

                    self.root.after(0, lambda s=score_msg: self.append_to_conversation(s, msg_type='citation_score', newline=True))
                    displayed_count += 1

                logging.info(f'score_sources_async: Displayed {displayed_count} sources, filtered {filtered_count} with score ≤10')
            except Exception as e:
                logging.error(f'score_sources_async: Error: {e}', exc_info=True)
                self.root.after(0, lambda: self.append_to_conversation(f'\n⚠️  Citation scoring error: {e}\n', msg_type='system', newline=True))

        # Start scoring in background thread
        thread = threading.Thread(target=score_thread, daemon=True)
        thread.start()

    def reset_conversation(self):
        """Reset the conversation context (no-op for File Search - each query is independent)."""
        # File Search queries are stateless, no conversation history to reset
        self.log_message('\n✓ Conversation context reset (File Search is stateless)\n', msg_type='system')

    def list_episodes(self):
        """List all loaded episodes."""
        self.log_message('\n' + '=' * 60, msg_type='separator')
        self.log_message('LOADED EPISODES', msg_type='header')
        self.log_message('=' * 60, msg_type='separator')
        for idx, transcript in enumerate(self.transcripts, 1):
            file_size_kb = transcript.get('file_size', 0) / 1024
            self.log_message(f'{idx:3d}. {transcript["filename"]}', msg_type='system')
            self.log_message(f'      Size: {file_size_kb:.1f} KB', msg_type='system')
        self.log_message('=' * 60, msg_type='separator')

    def show_statistics(self):
        """Show statistics about loaded transcripts."""
        self.log_message('\n' + '=' * 60, msg_type='separator')
        self.log_message('TRANSCRIPT STATISTICS', msg_type='header')
        self.log_message('=' * 60, msg_type='separator')

        total_episodes = len(self.transcripts)
        total_size = sum(t.get('file_size', 0) for t in self.transcripts)

        self.log_message(f'Total episodes:        {total_episodes}', msg_type='system')
        self.log_message(f'Total size:            {total_size / (1024 * 1024):.2f} MB', msg_type='system')
        self.log_message(f'File Search store:     {self.file_search_store_name or "Not created"}', msg_type='system')
        self.log_message(f'Uploaded files:        {len(self.uploaded_file_names)}', msg_type='system')
        self.log_message('=' * 60, msg_type='separator')

    def log_message(self, message, msg_type='system'):
        """Log a message to the conversation display with styling.

        Args:
            message: The message text
            msg_type: 'system', 'user', 'ai', 'header', or 'separator'
        """
        if self.conversation_display:
            # Temporarily enable for insertion
            self.conversation_display.config(state='normal')

            start_index = self.conversation_display.index(tk.END)
            self.conversation_display.insert(tk.END, message + '\n')
            end_index = self.conversation_display.index(tk.END)

            # Apply appropriate tag
            self.conversation_display.tag_add(msg_type, start_index, end_index)
            self.conversation_display.see(tk.END)

            # Disable again to make read-only
            self.conversation_display.config(state='disabled')
            self.root.update_idletasks()

    def append_to_conversation(self, text, msg_type='ai', newline=True):
        """Append text to conversation display with markdown parsing (for streaming).

        Args:
            text: The text to append
            msg_type: 'system', 'user', 'ai', 'header', or 'separator'
            newline: Whether to add a newline
        """
        if self.conversation_display:
            # Temporarily enable for insertion
            self.conversation_display.config(state='normal')

            start_index = self.conversation_display.index(tk.END)

            # Apply markdown parsing for AI responses
            if msg_type == 'ai':
                self.insert_markdown(text, msg_type)
            else:
                self.conversation_display.insert(tk.END, text)
                end_index = self.conversation_display.index(tk.END)
                self.conversation_display.tag_add(msg_type, start_index, end_index)

            if newline:
                self.conversation_display.insert(tk.END, '\n')

            self.conversation_display.see(tk.END)

            # Disable again to make read-only
            self.conversation_display.config(state='disabled')

    def insert_markdown(self, text, base_tag='ai'):
        """Insert text with markdown formatting applied."""
        import re

        start_pos = self.conversation_display.index(tk.END)

        # Split by code blocks first
        code_block_pattern = r'```(\w*)\n(.*?)```'
        parts = re.split(code_block_pattern, text, flags=re.DOTALL)

        for i, part in enumerate(parts):
            if i % 3 == 0:  # Regular text
                self.insert_inline_markdown(part, base_tag)
            elif i % 3 == 2:  # Code block content
                self.conversation_display.insert(tk.END, part, ('code_block', base_tag))

        end_pos = self.conversation_display.index(tk.END)
        self.conversation_display.tag_add(base_tag, start_pos, end_pos)

    def insert_inline_markdown(self, text, base_tag):
        """Insert text with inline markdown formatting (bold, italic, code)."""
        import re

        # Pattern for inline code, bold, italic
        pattern = r'(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)'
        parts = re.split(pattern, text)

        for part in parts:
            if part.startswith('**') and part.endswith('**'):
                # Bold
                self.conversation_display.insert(tk.END, part[2:-2], ('bold', base_tag))
            elif part.startswith('*') and part.endswith('*') and not part.startswith('**'):
                # Italic
                self.conversation_display.insert(tk.END, part[1:-1], ('italic', base_tag))
            elif part.startswith('`') and part.endswith('`'):
                # Inline code
                self.conversation_display.insert(tk.END, part[1:-1], ('code', base_tag))
            elif part.startswith('#'):
                # Heading
                self.conversation_display.insert(tk.END, part.lstrip('#').strip(), ('heading', base_tag))
            else:
                # Regular text
                if part:
                    self.conversation_display.insert(tk.END, part, base_tag)

    def _mark_response_end(self):
        """Mark the end position of the current AI response."""
        self.last_ai_response_end = self.conversation_display.index(tk.END + '-1c')

    def copy_last_response(self):
        """Copy the most recent AI response to clipboard."""
        try:
            if self.last_ai_response_start and self.last_ai_response_end:
                # Get the last AI response text
                response_text = self.conversation_display.get(
                    self.last_ai_response_start,
                    self.last_ai_response_end
                )
                # Copy to clipboard
                self.root.clipboard_clear()
                self.root.clipboard_append(response_text.strip())
                # Visual feedback
                self.update_status('✓ Response copied to clipboard', is_busy=False)
                self.root.after(2000, lambda: self.update_status(
                    f'Ready | {len(self.transcripts)} episodes loaded', is_busy=False
                ))
        except tk.TclError as e:
            print(f"Copy error: {e}")

    def select_all_text(self):
        """Select all text in conversation display."""
        self.conversation_display.tag_add(tk.SEL, '1.0', tk.END)
        self.conversation_display.mark_set(tk.INSERT, '1.0')
        self.conversation_display.see(tk.INSERT)

    def clear_conversation_window(self, event=None):
        """Clear the conversation display and conversation history."""
        logging.debug('clear_conversation_window: Starting clear operation')

        # Get current content length before clearing
        current_content = self.conversation_display.get('1.0', tk.END)
        logging.debug(f'clear_conversation_window: Current content length: {len(current_content)} chars')

        # Clear the conversation display (completely empty)
        self.conversation_display.delete('1.0', tk.END)
        logging.debug('clear_conversation_window: Called delete on conversation_display')

        # Verify it's empty
        after_content = self.conversation_display.get('1.0', tk.END)
        logging.debug(f'clear_conversation_window: After delete, content length: {len(after_content)} chars')

        # Force update
        self.conversation_display.update_idletasks()

        # Clear conversation history to reset context
        self.conversation_history = []
        logging.info('clear_conversation_window: Cleared conversation history and display')

        # Update status bar
        if self.status_label:
            self.status_label.config(text='✓ Conversation cleared')
            # Reset status after 2 seconds
            self.root.after(2000, lambda: self.status_label.config(text='Ready'))

        return 'break'  # Prevent default behavior

    def navigate_history_up(self, event=None):
        """Navigate to previous input in history (up arrow)."""
        if not self.input_history:
            return 'break'

        # Save current input if we're at the end of history
        if self.history_index == len(self.input_history):
            self.current_input = self.query_input.get('1.0', 'end-1c')

        # Move to older input
        if self.history_index > 0:
            self.history_index -= 1
            self.query_input.delete('1.0', tk.END)
            self.query_input.insert('1.0', self.input_history[self.history_index])

        return 'break'  # Prevent default behavior

    def navigate_history_down(self, event=None):
        """Navigate to next input in history (down arrow)."""
        if not self.input_history:
            return 'break'

        # Move to newer input
        if self.history_index < len(self.input_history):
            self.history_index += 1

            self.query_input.delete('1.0', tk.END)
            if self.history_index == len(self.input_history):
                # At the end, restore current input
                self.query_input.insert('1.0', self.current_input)
            else:
                self.query_input.insert('1.0', self.input_history[self.history_index])

        return 'break'  # Prevent default behavior

    def handle_return_key(self, event=None):
        """Handle Return key press - send message if SHIFT not held."""
        # Check if SHIFT is held - if so, allow default newline behavior
        if event.state & 0x1:  # SHIFT key modifier
            return None  # Allow default newline insertion

        # Otherwise, send the message
        self.send_message(event)
        return 'break'  # Prevent default newline after sending

    def send_message(self, event=None):
        """Handle sending a message."""
        # Get text from Text widget (instead of Entry)
        query = self.query_input.get('1.0', 'end-1c').strip()

        if not query:
            return

        # Add to input history
        self.input_history.append(query)
        self.history_index = len(self.input_history)
        self.current_input = ''

        # Save settings with updated history
        self.save_settings()

        # Clear input (Text widget uses different API)
        self.query_input.delete('1.0', tk.END)

        # Handle special commands
        if query.lower() in ['quit', 'exit', 'q']:
            self.root.quit()
            return

        if query.lower() == 'list':
            self.list_episodes()
            return

        if query.lower() == 'stats':
            self.show_statistics()
            return

        if query.lower() == 'reset':
            self.reset_conversation()
            return

        # Display user query with clear separation
        self.log_message('\n' + '─' * 80, msg_type='separator')
        self.log_message(f'💬 YOU:', msg_type='user')
        self.log_message(f'{query}', msg_type='user')
        self.log_message('─' * 80 + '\n', msg_type='separator')

        self.log_message('🤖 ASSISTANT:', msg_type='ai')

        # Mark start of AI response for copying
        self.last_ai_response_start = self.conversation_display.index(tk.END + '-1c')

        # Disable send button during processing
        self.send_button.config(state=tk.DISABLED)
        self.update_status('Processing...', is_busy=True)

        # Run chat in separate thread to avoid blocking GUI
        def chat_thread():
            try:
                result = self.chat(query)
                if result:
                    # Mark end of AI response
                    self.root.after(0, lambda: self._mark_response_end())
                    # Add final newline and separator after streaming
                    self.root.after(0, lambda: self.append_to_conversation('\n', msg_type='ai'))
                    self.root.after(0, lambda: self.log_message('─' * 80 + '\n', msg_type='separator'))
                else:
                    self.root.after(0, lambda: self.log_message('No response generated.\n', msg_type='system'))
            except Exception as e:
                self.root.after(0, lambda: self.log_message(f'Error: {e}\n', msg_type='system'))
            finally:
                # Re-enable send button
                self.root.after(0, lambda: self.send_button.config(state=tk.NORMAL))
                self.root.after(0, lambda: self.update_status(f'Ready | {len(self.transcripts)} episodes loaded', is_busy=False))

        thread = threading.Thread(target=chat_thread, daemon=True)
        thread.start()

    def update_status(self, message, is_busy=False):
        """Update status bar with color-coded state.

        Args:
            message: Status message text
            is_busy: Whether the system is busy (orange) or ready (green)
        """
        if self.status_label:
            bg_color = self.colors['status_busy'] if is_busy else self.colors['status_ready']
            self.status_label.config(text=message, background=bg_color, foreground='white')

    def create_gui(self):
        """Create the Tkinter GUI with ChatGPT-like layout."""
        self.root = tk.Tk()
        self.root.title('Podcast Transcript Search - Gemini AI')
        self.root.geometry('1400x800')

        # Configure grid weights for main layout
        self.root.grid_rowconfigure(0, weight=0)  # Header row
        self.root.grid_rowconfigure(1, weight=1)  # Content row
        self.root.grid_columnconfigure(0, weight=0)  # Sidebar (fixed width)
        self.root.grid_columnconfigure(1, weight=1)  # Chat area (expandable)

        # Create header spanning full width
        self.create_header()

        # Create sidebar for episode list
        self.create_sidebar()

        # Create main chat area
        self.create_chat_area()

        # Load and apply saved settings
        settings = self.load_settings()

        # Restore input history
        if 'input_history' in settings:
            self.input_history = settings['input_history']
            self.history_index = len(self.input_history)

        # Restore sidebar state
        if settings.get('sidebar_collapsed', False):
            # Apply collapsed state
            self.sidebar_collapsed = True
            self.sidebar_content.pack_forget()
            self.sidebar_frame.config(width=50)
            self.collapse_button.config(text='▶')

        # Restore last directory (for folder picker)
        if 'last_directory' in settings and settings['last_directory']:
            self.last_directory = settings['last_directory']

    def create_header(self):
        """Create the header spanning full width."""
        # Header frame spanning both columns
        header_container = tk.Frame(self.root, bg=self.colors['header_bg'])
        header_container.grid(row=0, column=0, columnspan=2, sticky=(tk.W, tk.E))

        # Main title
        title_label = tk.Label(
            header_container,
            text='🎙️ Interactive Transcript Chat',
            font=('Arial', 18, 'bold'),  # 10% reduction from 20pt
            bg=self.colors['header_bg'],
            fg=self.colors['header_fg'],
            pady=15
        )
        title_label.pack(fill=tk.X)

    def create_sidebar(self):
        """Create the left sidebar with episode list."""
        # Sidebar frame (now in row 1 since header is row 0)
        self.sidebar_frame = tk.Frame(self.root, bg=self.colors['sidebar_bg'], width=350, relief=tk.RAISED, borderwidth=2)
        self.sidebar_frame.grid(row=1, column=0, sticky=(tk.N, tk.S, tk.W, tk.E), padx=0, pady=0)
        self.sidebar_frame.grid_propagate(False)  # Prevent sidebar from shrinking

        # Collapse button at the top
        collapse_btn_frame = tk.Frame(self.sidebar_frame, bg=self.colors['sidebar_bg'])
        collapse_btn_frame.pack(fill=tk.X, pady=5, padx=5)

        self.collapse_button = tk.Button(
            collapse_btn_frame,
            text='◀ Hide',
            command=self.toggle_sidebar,
            font=('Arial', 12, 'bold'),
            bg=self.colors['sidebar_dark'],
            fg=self.colors['system_fg'],
            activebackground=self.colors['sidebar_bg'],
            relief=tk.FLAT,
            cursor='hand2',
            padx=10,
            pady=5
        )
        self.collapse_button.pack(side=tk.RIGHT)

        # Content frame that will be hidden when collapsed
        self.sidebar_content = tk.Frame(self.sidebar_frame, bg=self.colors['sidebar_bg'])
        self.sidebar_content.pack(fill=tk.BOTH, expand=True)

        # Load Directory button
        load_dir_frame = tk.Frame(self.sidebar_content, bg=self.colors['sidebar_bg'], pady=10, padx=15)
        load_dir_frame.pack(fill=tk.X)

        tk.Button(
            load_dir_frame,
            text='📂 Load Directory',
            command=self.load_directory,
            font=('Arial', 14, 'bold'),
            bg='#4caf50',  # Green
            fg='black',
            activebackground='#388e3c',
            activeforeground='black',
            relief=tk.FLAT,
            padx=16,
            pady=8,
            cursor='hand2'
        ).pack(fill=tk.X)

        # Act as speaker checkbox with Edit button
        speaker_frame = tk.Frame(self.sidebar_content, bg=self.colors['sidebar_bg'], pady=10, padx=15)
        speaker_frame.pack(fill=tk.X)

        # Create BooleanVar now that root window exists (default: checked)
        if self.act_as_speaker_var is None:
            self.act_as_speaker_var = tk.BooleanVar(value=True)

        # Container for Edit button and checkbox side by side
        speaker_row = tk.Frame(speaker_frame, bg=self.colors['sidebar_bg'])
        speaker_row.pack(fill=tk.X)

        # Edit button (on the left)
        tk.Button(
            speaker_row,
            text='Edit',
            command=self.edit_speaker_prompt,
            font=('Arial', 11),
            bg='#e0e0e0',
            fg='black',
            activebackground='#bdbdbd',
            activeforeground='black',
            relief=tk.FLAT,
            padx=8,
            pady=2,
            cursor='hand2'
        ).pack(side=tk.LEFT, padx=(0, 8))

        self.speaker_cb = tk.Checkbutton(
            speaker_row,
            text='🎭 Act as speaker if available',
            variable=self.act_as_speaker_var,
            font=('Arial', 12),
            bg=self.colors['sidebar_bg'],
            fg=self.colors['system_fg'],
            selectcolor=self.colors['sidebar_bg'],
            activebackground=self.colors['sidebar_bg'],
            activeforeground=self.colors['system_fg']
        )
        self.speaker_cb.pack(side=tk.LEFT)

        # Separator
        separator = tk.Frame(self.sidebar_content, height=1, bg=self.colors['sidebar_dark'])
        separator.pack(fill=tk.X, padx=15, pady=5)

        # Filter section
        filter_frame = tk.Frame(self.sidebar_content, bg=self.colors['sidebar_bg'], pady=10, padx=15)
        filter_frame.pack(fill=tk.X)

        tk.Label(
            filter_frame,
            text='🔍 Filter Episodes:',
            font=('Arial', 14, 'bold'),  # 10% reduction from 15pt
            bg=self.colors['sidebar_bg'],
            fg=self.colors['system_fg']
        ).pack(anchor=tk.W, pady=(0, 5))

        self.episode_search_var = tk.StringVar()
        self.episode_search_var.trace('w', lambda *args: self.filter_episodes())

        search_entry = tk.Entry(
            filter_frame,
            textvariable=self.episode_search_var,
            font=('Arial', 14),  # 10% reduction from 16pt
            bg='white',
            fg='black',
            relief=tk.SOLID,
            borderwidth=2
        )
        search_entry.pack(fill=tk.X, pady=(0, 10))

        # Select/Deselect all checkbox
        checkbox_frame = tk.Frame(self.sidebar_content, bg=self.colors['sidebar_bg'], pady=5, padx=15)
        checkbox_frame.pack(fill=tk.X)

        self.select_all_var = tk.BooleanVar(value=True)
        select_all_cb = tk.Checkbutton(
            checkbox_frame,
            text='☑ Select All Episodes',
            variable=self.select_all_var,
            command=self.toggle_all_episodes,
            font=('Arial', 14, 'bold'),  # 10% reduction from 16pt
            bg=self.colors['sidebar_bg'],
            fg='#4caf50',
            selectcolor=self.colors['sidebar_bg'],
            activebackground=self.colors['sidebar_bg'],
            activeforeground='#4caf50'
        )
        select_all_cb.pack(anchor=tk.W)

        # Reload button to apply selection changes
        tk.Button(
            checkbox_frame,
            text='🔄 Apply Selection',
            command=self.reload_selected_episodes,
            font=('Arial', 14, 'bold'),  # 10% reduction from 15pt
            bg='#2196f3',  # Blue for light mode
            fg='black',  # Black text for light mode
            activebackground='#1976d2',
            activeforeground='black',
            relief=tk.FLAT,
            padx=16,  # 33% reduction from 24
            pady=8,   # 33% reduction from 12
            cursor='hand2'
        ).pack(pady=(15, 0), fill=tk.X)

        # Episode list with scrollbar
        list_frame = tk.Frame(self.sidebar_content, bg=self.colors['sidebar_bg'], padx=13, pady=13)  # 33% reduction from 20
        list_frame.pack(fill=tk.BOTH, expand=True)

        scrollbar = tk.Scrollbar(list_frame)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # Canvas for scrollable checkboxes
        self.episode_canvas = tk.Canvas(
            list_frame,
            bg=self.colors['sidebar_dark'],
            highlightthickness=0,
            yscrollcommand=scrollbar.set
        )
        self.episode_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.config(command=self.episode_canvas.yview)

        # Frame inside canvas for checkboxes
        self.episode_frame = tk.Frame(self.episode_canvas, bg=self.colors['sidebar_dark'])
        self.episode_canvas.create_window((0, 0), window=self.episode_frame, anchor=tk.NW)

        # Bind mousewheel/trackpad scrolling (platform-specific)
        def on_mousewheel(event):
            if sys.platform == 'darwin':  # macOS
                # macOS trackpad returns delta directly
                self.episode_canvas.yview_scroll(int(-1 * event.delta), "units")
            else:
                # Windows/Linux
                self.episode_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        # Bind to canvas and frame for better trackpad support
        self.episode_canvas.bind("<MouseWheel>", on_mousewheel)
        self.episode_frame.bind("<MouseWheel>", on_mousewheel)

        # For Linux with mouse wheel
        if sys.platform.startswith('linux'):
            self.episode_canvas.bind("<Button-4>", lambda e: self.episode_canvas.yview_scroll(-1, "units"))
            self.episode_canvas.bind("<Button-5>", lambda e: self.episode_canvas.yview_scroll(1, "units"))

        # Episode count label
        self.episode_count_label = tk.Label(
            self.sidebar_content,
            text='0 episodes loaded',
            font=('Arial', 12),  # 10% reduction from 13pt
            bg=self.colors['sidebar_bg'],
            fg=self.colors['system_fg'],
            pady=11  # 33% reduction from 16
        )
        self.episode_count_label.pack(fill=tk.X)

    def create_chat_area(self):
        """Create the main chat area on the right."""
        # Main frame for chat (now in row 1 since header is row 0)
        main_frame = tk.Frame(self.root, bg=self.colors['bg'])
        main_frame.grid(row=1, column=1, sticky=(tk.W, tk.E, tk.N, tk.S))
        main_frame.grid_rowconfigure(0, weight=1)
        main_frame.grid_columnconfigure(0, weight=1)

        # Conversation display
        self.conversation_display = scrolledtext.ScrolledText(
            main_frame,
            wrap=tk.WORD,
            font=('Arial', 15),  # 10% reduction from 17pt
            bg=self.colors['bg'],
            fg=self.colors['system_fg'],
            insertbackground='black',
            selectbackground='#bbdefb',
            relief=tk.FLAT,
            padx=20,  # 33% reduction from 30
            pady=20,  # 33% reduction from 30
            state='disabled'  # Make read-only by default
        )
        self.conversation_display.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S), padx=13, pady=(13, 5))

        # Copy button frame below conversation
        copy_frame = tk.Frame(main_frame, bg=self.colors['bg'])
        copy_frame.grid(row=1, column=0, sticky=(tk.E), padx=13, pady=(0, 5))

        copy_button = tk.Button(
            copy_frame,
            text='📋',
            command=self.copy_last_response,
            font=('Arial', 16),
            bg=self.colors['sidebar_bg'],
            fg=self.colors['system_fg'],
            activebackground=self.colors['sidebar_dark'],
            relief=tk.FLAT,
            cursor='hand2',
            padx=5,
            pady=3,
            borderwidth=0
        )
        copy_button.pack(side=tk.RIGHT)

        # Tooltip hint
        tk.Label(
            copy_frame,
            text='Copy last response',
            font=('Arial', 9),
            bg=self.colors['bg'],
            fg='#999999'
        ).pack(side=tk.RIGHT, padx=(0, 5))

        # Configure text tags for message types
        self.conversation_display.tag_config(
            'user',
            background=self.colors['user_bg'],
            foreground=self.colors['user_fg'],
            font=('Arial', 18, 'bold'),  # 10% reduction from 20pt
            spacing1=20,  # 33% reduction from 30
            spacing3=20,
            lmargin1=13,  # 33% reduction from 20
            lmargin2=13,
            borderwidth=2,
            relief='solid',
            wrap='word'
        )

        self.conversation_display.tag_config(
            'ai',
            background=self.colors['ai_bg'],
            foreground=self.colors['ai_fg'],
            font=('Arial', 17),  # 10% reduction from 19pt
            spacing1=4,  # 33% reduction from 6 for tighter paragraph spacing
            spacing3=4,  # 33% reduction from 6 for tighter paragraph spacing
            lmargin1=13,
            lmargin2=13,
            borderwidth=2,
            relief='solid',
            wrap='word'
        )

        self.conversation_display.tag_config(
            'system',
            background=self.colors['system_bg'],
            foreground=self.colors['system_fg'],
            font=('Arial', 14),  # 10% reduction from 16pt
            spacing1=4,
            spacing3=4,
            lmargin1=7,  # 33% reduction from 10
            lmargin2=7,
            wrap='word'
        )

        self.conversation_display.tag_config(
            'header',
            background=self.colors['header_bg'],
            foreground=self.colors['header_fg'],
            font=('Arial', 19, 'bold'),  # 10% reduction from 21pt
            spacing1=16,  # 33% reduction from 24
            spacing3=16,
            lmargin1=11,  # 33% reduction from 16
            lmargin2=11
        )

        self.conversation_display.tag_config(
            'separator',
            foreground='#9e9e9e',
            font=('Courier', 14, 'bold'),  # 10% reduction from 15pt
            spacing1=4,
            spacing3=4
        )

        # Markdown formatting tags
        self.conversation_display.tag_config(
            'bold',
            font=('Arial', 17, 'bold')  # 10% reduction from 19pt
        )

        self.conversation_display.tag_config(
            'italic',
            font=('Arial', 17, 'italic')  # 10% reduction from 19pt
        )

        self.conversation_display.tag_config(
            'code',
            font=('Courier', 14),  # 10% reduction from 16pt
            background='#f5f5f5',
            foreground='#d32f2f'
        )

        self.conversation_display.tag_config(
            'code_block',
            font=('Courier', 14),  # 10% reduction from 16pt
            background='#f5f5f5',
            foreground='#212121',
            lmargin1=20,  # 33% reduction from 30
            lmargin2=20,
            spacing1=7,  # 33% reduction from 10
            spacing3=7,
            wrap='char'
        )

        self.conversation_display.tag_config(
            'heading',
            font=('Arial', 19, 'bold'),  # 10% reduction from 21pt
            foreground='#1976d2',
            spacing1=4,  # 33% reduction from 6 for tighter spacing
            spacing3=3   # 33% reduction from 4 for tighter spacing
        )

        # Citation tags
        self.conversation_display.tag_config(
            'citation_header',
            font=('Arial', 16, 'bold'),
            foreground='#6a1b9a',  # Purple for citations header
            spacing1=8,
            spacing3=4
        )

        self.conversation_display.tag_config(
            'citation',
            font=('Arial', 14),
            foreground='#7b1fa2',  # Purple for citations
            lmargin1=20,
            lmargin2=20,
            spacing1=2,
            spacing3=2
        )

        self.conversation_display.tag_config(
            'citation_debug',
            font=('Courier', 12, 'italic'),
            foreground='#9c27b0',  # Light purple for debug snippets
            background='#f3e5f5',
            lmargin1=40,
            lmargin2=40,
            spacing1=2,
            spacing3=2,
            wrap='word'
        )

        self.conversation_display.tag_config(
            'citation_score',
            font=('Arial', 14),
            foreground='#7b1fa2',  # Purple for citation scores
            lmargin1=20,
            lmargin2=20,
            spacing1=4,
            spacing3=4,
            wrap='word'
        )

        # Input frame
        input_frame = tk.Frame(main_frame, bg='#e0e0e0', relief=tk.RAISED, borderwidth=2)
        input_frame.grid(row=2, column=0, sticky=(tk.W, tk.E), padx=13, pady=(0, 13))
        input_frame.grid_columnconfigure(0, weight=1)

        # Query input (multi-line Text widget)
        self.query_input = tk.Text(
            input_frame,
            font=('Arial', 18),  # 10% reduction from 20pt
            bg=self.colors['input_bg'],
            fg=self.colors['input_fg'],
            insertbackground='black',
            relief=tk.SOLID,
            borderwidth=2,
            height=3,  # 3 lines visible
            wrap=tk.WORD
        )
        self.query_input.grid(row=0, column=0, sticky=(tk.W, tk.E), padx=7, pady=7)

        # Bind RETURN to send (without SHIFT)
        self.query_input.bind('<Return>', self.handle_return_key)

        # Bind SHIFT+RETURN to insert newline (default behavior, but explicit)
        self.query_input.bind('<Shift-Return>', lambda e: None)  # Allow default newline

        # Bind arrow keys for input history navigation
        self.query_input.bind('<Up>', self.navigate_history_up)
        self.query_input.bind('<Down>', self.navigate_history_down)

        # Bind clear conversation shortcut (Command+L on Mac, Ctrl+L on others)
        if sys.platform == 'darwin':  # macOS
            self.root.bind('<Command-l>', self.clear_conversation_window)
        else:
            self.root.bind('<Control-l>', self.clear_conversation_window)

        self.query_input.focus()

        # Send button
        self.send_button = tk.Button(
            input_frame,
            text='📤 Send',
            command=self.send_message,
            font=('Arial', 17, 'bold'),  # 10% reduction from 19pt
            bg='#4caf50',  # Green for light mode
            fg='black',  # Black text for light mode
            activebackground='#45a049',
            activeforeground='black',
            relief=tk.FLAT,
            padx=33,  # 33% reduction from 50
            pady=11,  # 33% reduction from 16
            cursor='hand2'
        )
        self.send_button.grid(row=0, column=1, padx=7, pady=7)

        # Status bar
        status_frame = tk.Frame(main_frame)
        status_frame.grid(row=3, column=0, sticky=(tk.W, tk.E), padx=13, pady=(0, 13))

        self.status_label = tk.Label(
            status_frame,
            text='Initializing...',
            font=('Arial', 14, 'bold'),  # 10% reduction from 16pt
            relief=tk.FLAT,
            anchor=tk.W,
            bg=self.colors['status_busy'],
            fg='white',
            padx=16,  # 33% reduction from 24
            pady=11   # 33% reduction from 16
        )
        self.status_label.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # Shortcuts legend (platform-specific)
        if sys.platform == 'darwin':  # macOS
            shortcuts_text = 'Shortcuts: Enter = Send | ⌘L = Clear'
        else:
            shortcuts_text = 'Shortcuts: Enter = Send | Ctrl+L = Clear'

        shortcuts_label = tk.Label(
            status_frame,
            text=shortcuts_text,
            font=('Arial', 11),
            relief=tk.FLAT,
            anchor=tk.E,
            bg=self.colors['sidebar_bg'],
            fg=self.colors['system_fg'],
            padx=16,
            pady=11
        )
        shortcuts_label.pack(side=tk.RIGHT)

        # Display welcome message
        self.log_message('=' * 80, msg_type='separator')
        self.log_message('INTERACTIVE TRANSCRIPT CHAT', msg_type='header')
        self.log_message('=' * 80, msg_type='separator')
        self.log_message(f'Using Gemini model: {self.model_name}', msg_type='system')
        self.log_message(f'Mode: Conversational with selected episodes', msg_type='system')
        self.log_message('\n💡 Select episodes from the sidebar to include in the conversation', msg_type='system')
        self.log_message('=' * 80, msg_type='separator')
        self.log_message('\n', msg_type='system')

    def populate_episode_list(self):
        """Populate the episode list with checkboxes."""
        # Clear existing checkboxes
        for widget in self.episode_frame.winfo_children():
            widget.destroy()
        self.episode_checkboxes.clear()

        # Create checkbox for each episode
        for idx, transcript in enumerate(self.transcripts):
            var = tk.BooleanVar(value=True)  # Default to selected
            self.episode_checkboxes[idx] = var

            # Create frame for each episode
            ep_frame = tk.Frame(self.episode_frame, bg=self.colors['sidebar_dark'])
            ep_frame.pack(fill=tk.X, padx=10, pady=6)

            # Checkbox
            cb = tk.Checkbutton(
                ep_frame,
                text=f"{idx + 1}. {transcript['filename'][:40]}...",
                variable=var,
                font=('Arial', 12),  # 10% reduction from 13pt
                bg=self.colors['sidebar_dark'],
                fg=self.colors['system_fg'],
                selectcolor=self.colors['sidebar_dark'],
                activebackground=self.colors['sidebar_dark'],
                activeforeground=self.colors['system_fg'],
                anchor=tk.W,
                wraplength=400  # 33% reduction from 600
            )
            cb.pack(fill=tk.X)

        # Update canvas scroll region
        self.episode_frame.update_idletasks()
        self.episode_canvas.config(scrollregion=self.episode_canvas.bbox("all"))

        # Update count
        self.episode_count_label.config(text=f'{len(self.transcripts)} episodes loaded')

    def filter_episodes(self):
        """Filter episode list based on search query."""
        search_query = self.episode_search_var.get().lower()

        # Clear existing checkboxes
        for widget in self.episode_frame.winfo_children():
            widget.destroy()

        visible_count = 0

        # Show only matching episodes
        for idx, transcript in enumerate(self.transcripts):
            filename = transcript['filename'].lower()

            if search_query in filename:
                var = self.episode_checkboxes.get(idx)
                if not var:
                    var = tk.BooleanVar(value=True)
                    self.episode_checkboxes[idx] = var

                # Create frame for episode
                ep_frame = tk.Frame(self.episode_frame, bg=self.colors['sidebar_dark'])
                ep_frame.pack(fill=tk.X, padx=10, pady=6)

                # Checkbox
                cb = tk.Checkbutton(
                    ep_frame,
                    text=f"{idx + 1}. {transcript['filename'][:40]}...",
                    variable=var,
                    font=('Arial', 12),  # 10% reduction from 13pt
                    bg=self.colors['sidebar_dark'],
                    fg=self.colors['system_fg'],
                    selectcolor=self.colors['sidebar_dark'],
                    activebackground=self.colors['sidebar_dark'],
                    activeforeground=self.colors['system_fg'],
                    anchor=tk.W,
                    wraplength=400  # 33% reduction from 600
                )
                cb.pack(fill=tk.X)
                visible_count += 1

        # Update canvas scroll region
        self.episode_frame.update_idletasks()
        self.episode_canvas.config(scrollregion=self.episode_canvas.bbox("all"))

        # Update count label
        if search_query:
            self.episode_count_label.config(text=f'{visible_count} of {len(self.transcripts)} episodes')
        else:
            self.episode_count_label.config(text=f'{len(self.transcripts)} episodes loaded')

    def toggle_all_episodes(self):
        """Toggle all episodes based on Select All checkbox."""
        select_all = self.select_all_var.get()
        for var in self.episode_checkboxes.values():
            var.set(select_all)

    def select_all_episodes(self):
        """Select all episodes (or all visible if filtered)."""
        self.select_all_var.set(True)
        for var in self.episode_checkboxes.values():
            var.set(True)

    def deselect_all_episodes(self):
        """Deselect all episodes."""
        self.select_all_var.set(False)
        for var in self.episode_checkboxes.values():
            var.set(False)

    def get_selected_episodes(self):
        """Get list of selected episode indices."""
        return [idx for idx, var in self.episode_checkboxes.items() if var.get()]

    def load_settings(self):
        """Load GUI settings from file."""
        try:
            if self.settings_file.exists():
                with open(self.settings_file, 'r') as f:
                    return json.load(f)
        except Exception as e:
            print(f"Warning: Could not load settings: {e}")
        return {}

    def save_settings(self):
        """Save GUI settings to file."""
        settings = {
            'sidebar_collapsed': self.sidebar_collapsed,
            'input_history': self.input_history[-100:],  # Keep last 100 items
            'last_directory': self.last_directory
        }
        try:
            with open(self.settings_file, 'w') as f:
                json.dump(settings, f, indent=2)
        except Exception as e:
            print(f"Warning: Could not save settings: {e}")

    def edit_speaker_prompt(self):
        """Open a plain text editor for the speaker.txt file in the current directory."""
        # Check if transcripts are loaded
        if not self.transcripts:
            messagebox.showwarning(
                'No Directory Loaded',
                'Please load a directory first using the "Load Directory" button.'
            )
            return

        # Determine the transcripts directory
        first_file_path = Path(self.transcripts[0]['file_path'])
        if len(self.transcripts) == 1:
            transcripts_dir = first_file_path.parent
        else:
            transcripts_dir = first_file_path.parent

        speaker_file = transcripts_dir / 'speaker.txt'

        # Load existing content or use default
        if speaker_file.exists():
            try:
                with open(speaker_file, 'r', encoding='utf-8') as f:
                    content = f.read()
            except Exception as e:
                messagebox.showerror('Error', f'Could not read speaker.txt: {e}')
                return
        else:
            # Use default system prompt
            content = self.default_system_instruction

        # Create editor window
        editor_window = tk.Toplevel(self.root)
        editor_window.title(f'Edit Speaker Prompt - {speaker_file.name}')
        editor_window.geometry('700x500')
        editor_window.configure(bg='#ffffff')

        # Make window modal
        editor_window.transient(self.root)
        editor_window.grab_set()

        # Instructions label
        instructions = tk.Label(
            editor_window,
            text=f'Editing: {speaker_file}\nThis prompt defines how the AI responds when "Act as speaker" is enabled.',
            font=('Arial', 11),
            bg='#ffffff',
            fg='#666666',
            justify=tk.LEFT,
            padx=10,
            pady=10
        )
        instructions.pack(fill=tk.X)

        # Text editor
        text_frame = tk.Frame(editor_window, bg='#ffffff')
        text_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))

        text_editor = scrolledtext.ScrolledText(
            text_frame,
            font=('Courier', 12),
            bg='#fafafa',
            fg='#000000',
            wrap=tk.WORD,
            relief=tk.SOLID,
            borderwidth=1
        )
        text_editor.pack(fill=tk.BOTH, expand=True)
        text_editor.insert('1.0', content)

        # Button frame
        button_frame = tk.Frame(editor_window, bg='#ffffff')
        button_frame.pack(fill=tk.X, padx=10, pady=10)

        def save_and_close():
            """Save the content and close the editor."""
            new_content = text_editor.get('1.0', tk.END).strip()
            try:
                with open(speaker_file, 'w', encoding='utf-8') as f:
                    f.write(new_content)
                # Update the in-memory speaker instruction
                self.speaker_system_instruction = new_content if new_content else None
                self.log_message(f'✓ Saved speaker prompt to {speaker_file.name}', msg_type='system')
                editor_window.destroy()
            except Exception as e:
                messagebox.showerror('Error', f'Could not save speaker.txt: {e}')

        def cancel():
            """Close without saving."""
            editor_window.destroy()

        # Save button
        tk.Button(
            button_frame,
            text='Save',
            command=save_and_close,
            font=('Arial', 12, 'bold'),
            bg='#4caf50',
            fg='black',
            activebackground='#388e3c',
            activeforeground='black',
            relief=tk.FLAT,
            padx=20,
            pady=8,
            cursor='hand2'
        ).pack(side=tk.RIGHT, padx=(10, 0))

        # Cancel button
        tk.Button(
            button_frame,
            text='Cancel',
            command=cancel,
            font=('Arial', 12),
            bg='#e0e0e0',
            fg='black',
            activebackground='#bdbdbd',
            activeforeground='black',
            relief=tk.FLAT,
            padx=20,
            pady=8,
            cursor='hand2'
        ).pack(side=tk.RIGHT)

        # Focus on text editor
        text_editor.focus_set()

    def toggle_sidebar(self):
        """Toggle sidebar collapsed/expanded state."""
        self.sidebar_collapsed = not self.sidebar_collapsed

        if self.sidebar_collapsed:
            # Hide content and shrink sidebar
            self.sidebar_content.pack_forget()
            self.sidebar_frame.config(width=50)
            self.collapse_button.config(text='▶')
        else:
            # Show content and expand sidebar
            self.sidebar_content.pack(fill=tk.BOTH, expand=True)
            self.sidebar_frame.config(width=350)
            self.collapse_button.config(text='◀ Hide')

        # Save state
        self.save_settings()

    def load_directory(self):
        """Open folder picker and load transcripts from the selected directory."""
        from tkinter import filedialog

        # Determine initial directory: last used, or Documents folder as fallback
        if self.last_directory and Path(self.last_directory).exists():
            initial_dir = self.last_directory
        else:
            initial_dir = str(Path.home() / 'Documents')

        # Open folder picker dialog
        selected_dir = filedialog.askdirectory(
            title='Select Transcripts Directory',
            initialdir=initial_dir
        )

        if not selected_dir:
            # User cancelled
            return

        transcripts_path = Path(selected_dir)

        # Save the selected directory for next time
        self.last_directory = str(transcripts_path)
        self.save_settings()

        # Check if directory contains .txt files
        txt_files = list(transcripts_path.glob('*.txt'))
        if not txt_files:
            messagebox.showwarning(
                'No Transcripts Found',
                f'No .txt files found in:\n{transcripts_path}\n\nPlease select a directory containing transcript files.'
            )
            return

        self.log_message('\n' + '=' * 80, msg_type='separator')
        self.log_message(f'📂 Loading new directory: {transcripts_path}', msg_type='system')
        self.log_message('=' * 80, msg_type='separator')

        self.update_status('Loading new directory...', is_busy=True)

        # Run loading in background thread
        def load_dir_thread():
            try:
                # Delete existing File Search store if it exists
                if self.file_search_store_name:
                    try:
                        logging.debug(f'load_directory: Deleting old store {self.file_search_store_name}')
                        self.client.file_search_stores.delete(
                            name=self.file_search_store_name,
                            config={'force': True}
                        )
                        self.root.after(0, lambda: self.log_message('✓ Deleted old File Search store', msg_type='system'))
                    except Exception as e:
                        logging.warning(f'load_directory: Error deleting store: {e}')
                    self.file_search_store_name = None
                    self.file_search_store = None

                # Clear existing state
                self.transcripts = []
                self.uploaded_file_names = []
                self.file_uri_to_name = {}
                self.conversation_history = []
                self.speaker_system_instruction = None

                # Load transcripts from new directory
                if not self.load_transcripts(transcripts_path):
                    self.root.after(0, lambda: messagebox.showerror('Load Failed', 'Failed to load transcripts from the selected directory.'))
                    self.root.after(0, lambda: self.update_status('No transcripts loaded', is_busy=False))
                    return

                # Populate episode list
                self.root.after(0, lambda: self.populate_episode_list())

                # Check for cached File Search store for this directory
                cached_store = self.load_cached_store()
                transcripts_path_absolute = str(transcripts_path.resolve())
                cached_path_absolute = str(Path(cached_store['transcripts_path']).resolve()) if cached_store else None

                if cached_store and cached_path_absolute == transcripts_path_absolute:
                    # Reuse existing store
                    self.file_search_store_name = cached_store['store_name']
                    self.uploaded_file_names = cached_store['uploaded_files']
                    self.file_uri_to_name = cached_store.get('file_uri_to_name', {})
                    logging.info(f'load_directory: Reusing cached File Search store: {self.file_search_store_name}')
                    self.root.after(0, lambda: self.log_message(f'♻️  Reusing existing File Search store ({len(cached_store["uploaded_files"])} files)', msg_type='system'))

                    # Check if there are new files to upload
                    all_indices = list(range(len(self.transcripts)))
                    if not self.upload_selected_transcripts(all_indices):
                        self.root.after(0, lambda: messagebox.showerror('Upload Failed', 'Failed to upload transcripts.'))
                        return
                else:
                    # Upload all transcripts to new store
                    all_indices = list(range(len(self.transcripts)))
                    if not self.upload_selected_transcripts(all_indices):
                        self.root.after(0, lambda: messagebox.showerror('Upload Failed', 'Failed to upload transcripts.'))
                        return

                # Update episode list after upload
                self.root.after(0, lambda: self.populate_episode_list())

                self.root.after(0, lambda: self.log_message(f'✓ Loaded {len(self.transcripts)} episodes successfully\n', msg_type='system'))
                self.root.after(0, lambda: self.update_status(f'Ready | {len(self.transcripts)} episodes loaded', is_busy=False))

            except Exception as e:
                logging.error(f'load_directory: Error: {e}', exc_info=True)
                self.root.after(0, lambda: self.log_message(f'✗ Error: {e}\n', msg_type='system'))
                self.root.after(0, lambda: self.update_status('Error loading directory', is_busy=False))

        thread = threading.Thread(target=load_dir_thread, daemon=True)
        thread.start()

    def reload_selected_episodes(self):
        """Apply episode filter using metadata_filter (no re-upload needed)."""
        selected_indices = self.get_selected_episodes()

        if not selected_indices:
            messagebox.showwarning(
                'No Episodes Selected',
                'Please select at least one episode to include in the conversation.'
            )
            return

        # Build metadata filter from selected episodes
        new_filter = self._build_metadata_filter(selected_indices)
        self.active_metadata_filter = new_filter

        # Log the change
        if new_filter is None:
            self.log_message(f'🔍 Filter cleared - searching all {len(self.transcripts)} episodes', msg_type='system')
            self.update_status(f'Ready | All {len(self.transcripts)} episodes', is_busy=False)
        else:
            episode_names = [self.transcripts[i]['filename'] for i in selected_indices[:3]]
            preview = ', '.join(episode_names)
            if len(selected_indices) > 3:
                preview += f' (+{len(selected_indices) - 3} more)'
            self.log_message(f'🔍 Filter applied - searching {len(selected_indices)} episodes: {preview}', msg_type='system')
            self.update_status(f'Ready | {len(selected_indices)} of {len(self.transcripts)} episodes filtered', is_busy=False)

        logging.info(f'reload_selected_episodes: Applied metadata filter for {len(selected_indices)} episodes')

    def run(self):
        """Start the GUI."""
        if self.root:
            self.update_status(f'Ready | {len(self.transcripts)} episodes loaded')
            self.root.mainloop()


def main():
    # Parse command line arguments
    parser = argparse.ArgumentParser(
        description='Interactive GUI for searching podcast transcripts using Google Gemini AI'
    )
    parser.add_argument(
        'transcripts_path',
        nargs='?',
        default=None,
        help='Directory containing transcript files or path to a single transcript file (optional - use Load Directory button if not specified)'
    )
    parser.add_argument(
        '--store-file',
        '-s',
        type=str,
        help='Path to a specific File Search store cache file to load (instead of default ~/.transcript_search_filesearch_store.json)'
    )
    parser.add_argument(
        '--debug',
        '-d',
        action='store_true',
        help='Enable debug logging and show source text snippets in citations'
    )
    args = parser.parse_args()

    # Configure logging based on debug flag
    if args.debug:
        logging.basicConfig(
            level=logging.DEBUG,
            format='%(asctime)s [%(levelname)s] %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S',
            stream=sys.stdout
        )
        logging.info('Debug logging enabled')
    else:
        logging.basicConfig(level=logging.WARNING)

    # Load environment variables from .env file
    # First try current directory
    load_dotenv()

    # For PyInstaller bundled app, also check the app bundle directories
    if getattr(sys, 'frozen', False):
        # Running as bundled app
        bundle_dir = os.path.dirname(sys.executable)
        # PyInstaller puts resources in _internal or parent directories
        possible_env_paths = [
            os.path.join(bundle_dir, '.env'),
            os.path.join(bundle_dir, '..', 'Resources', '.env'),
            os.path.join(bundle_dir, '_internal', '.env'),
        ]
        for env_path in possible_env_paths:
            if os.path.exists(env_path):
                load_dotenv(env_path)
                break

    # Get API key from environment
    api_key = os.getenv('GOOGLE_API_KEY') or os.getenv('GEMINI_API_KEY')

    if not api_key:
        messagebox.showerror(
            'API Key Missing',
            'GOOGLE_API_KEY or GEMINI_API_KEY environment variable not set.\n\n'
            'To set it:\n'
            '  export GOOGLE_API_KEY="your-api-key-here"\n\n'
            'Get your API key at: https://makersuite.google.com/app/apikey'
        )
        sys.exit(1)

    # Initialize searcher with debug flag
    searcher = TranscriptSearcherGUI(api_key, debug=args.debug)

    # Store custom cache file path if provided (will be used instead of auto-generated)
    custom_cache_file = Path(args.store_file) if args.store_file else None
    if custom_cache_file:
        logging.info(f'main: Custom cache file will be used: {args.store_file}')

    # Create GUI first
    searcher.create_gui()

    # Only load transcripts if a path was provided
    if args.transcripts_path:
        transcripts_path = Path(args.transcripts_path)

        if not transcripts_path.exists():
            messagebox.showerror(
                'Transcripts Not Found',
                f'{transcripts_path} not found.\n\n'
                'Please run transcribe_episodes.py first or use the Load Directory button.'
            )
            # Don't exit - just show the empty GUI
            searcher.log_message('No transcripts loaded. Use the "Load Directory" button to select a folder.', msg_type='system')
            searcher.update_status('No transcripts loaded - use Load Directory', is_busy=False)
            searcher.run()
            return

        # Load and upload in background thread
        def init_thread():
            # Load transcripts (this sets auto-generated cache file path)
            if not searcher.load_transcripts(transcripts_path):
                messagebox.showerror('No Transcripts', 'No transcripts found.')
                searcher.root.quit()
                return

            # Override with custom cache file if provided
            if custom_cache_file:
                searcher.store_cache_file = custom_cache_file
                logging.info(f'init_thread: Overriding with custom cache file: {custom_cache_file}')

            # Populate episode list
            searcher.root.after(0, lambda: searcher.populate_episode_list())

            # Check for cached File Search store
            cached_store = searcher.load_cached_store()
            # Compare absolute paths to handle relative vs absolute path differences
            transcripts_path_absolute = str(transcripts_path.resolve())
            cached_path_absolute = str(Path(cached_store['transcripts_path']).resolve()) if cached_store else None
            if cached_store and cached_path_absolute == transcripts_path_absolute:
                # Reuse existing store
                searcher.file_search_store_name = cached_store['store_name']
                searcher.uploaded_file_names = cached_store['uploaded_files']
                searcher.file_uri_to_name = cached_store.get('file_uri_to_name', {})
                logging.info(f'init_thread: Reusing cached File Search store: {searcher.file_search_store_name}')
                logging.info(f'init_thread: Loaded {len(searcher.file_uri_to_name)} file URI mappings from cache')
                searcher.root.after(0, lambda: searcher.log_message(f'♻️  Reusing existing File Search store ({len(cached_store["uploaded_files"])} files)', msg_type='system'))

                # Check if there are new files to upload (files in directory but not in cache)
                all_indices = list(range(len(searcher.transcripts)))
                if not searcher.upload_selected_transcripts(all_indices):
                    messagebox.showerror('Upload Failed', 'Failed to upload remaining transcripts.')
                    searcher.root.quit()
                    return
            else:
                # Upload all episodes initially (all selected by default)
                all_indices = list(range(len(searcher.transcripts)))
                if not searcher.upload_selected_transcripts(all_indices):
                    messagebox.showerror('Upload Failed', 'Failed to upload transcripts.')
                    searcher.root.quit()
                    return

            # Reset episode list after upload to ensure clean state
            searcher.root.after(0, lambda: searcher.populate_episode_list())

            # Update status
            searcher.root.after(0, lambda: searcher.update_status(f'Ready | {len(searcher.transcripts)} episodes loaded', is_busy=False))

        # Start initialization in background
        thread = threading.Thread(target=init_thread, daemon=True)
        thread.start()
    else:
        # No path provided - show empty GUI with instructions
        searcher.log_message('Welcome! Use the "Load Directory" button to select a folder containing transcript files.', msg_type='system')
        searcher.update_status('No transcripts loaded - use Load Directory', is_busy=False)

    # Run GUI
    searcher.run()


if __name__ == '__main__':
    main()
