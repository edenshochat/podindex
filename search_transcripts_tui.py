#!/usr/bin/env python3
"""
ChatGPT-like terminal UI for searching podcast transcriptions using Textual.
"""

import os
import sys
from pathlib import Path
from threading import Thread
from textual.app import App, ComposeResult
from textual.containers import ScrollableContainer, Horizontal, Vertical
from textual.widgets import Header, Footer, Input, Static, Label
from textual.binding import Binding
from textual.reactive import reactive
from rich.markdown import Markdown
from rich.console import Group
from rich.panel import Panel
from rich.text import Text

# Import the TranscriptSearcher from the original script
from search_transcripts import TranscriptSearcher


class Message(Static):
    """A chat message widget."""

    def __init__(self, content: str, is_user: bool = False, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.content = content
        self.is_user = is_user
        self.update_content()

    def update_content(self):
        """Update the message display."""
        if self.is_user:
            # User message - blue with right alignment
            text = Text(self.content, style="bold cyan")
            panel = Panel(
                text,
                title="You",
                title_align="left",
                border_style="cyan",
                padding=(0, 1),
            )
        else:
            # AI message - green with markdown rendering
            try:
                md = Markdown(self.content)
                panel = Panel(
                    md,
                    title="Assistant",
                    title_align="left",
                    border_style="green",
                    padding=(0, 1),
                )
            except Exception:
                # Fallback to plain text if markdown fails
                text = Text(self.content, style="green")
                panel = Panel(
                    text,
                    title="Assistant",
                    title_align="left",
                    border_style="green",
                    padding=(0, 1),
                )

        self.update(panel)


class LoadingIndicator(Static):
    """A loading indicator for when AI is thinking."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.update("🤖 Assistant is thinking...")

    def on_mount(self):
        """Set styling when mounted."""
        self.styles.color = "yellow"
        self.styles.italic = True
        self.styles.padding = (1, 2)


class ChatContainer(ScrollableContainer):
    """Scrollable container for chat messages."""

    can_focus = False


class TranscriptChatApp(App):
    """A ChatGPT-like TUI for searching podcast transcripts."""

    CSS = """
    Screen {
        background: $surface;
    }

    #chat-container {
        height: 1fr;
        background: $surface;
        border: solid $primary;
    }

    #input-container {
        height: auto;
        background: $panel;
        padding: 1;
    }

    Input {
        width: 100%;
    }

    Message {
        margin: 1 2;
    }

    #status-bar {
        background: $accent;
        color: $text;
        height: 1;
        padding: 0 1;
    }

    LoadingIndicator {
        margin: 1 2;
    }
    """

    BINDINGS = [
        Binding("ctrl+c", "quit", "Quit", show=True),
        Binding("ctrl+r", "reset", "Reset Chat", show=True),
        Binding("ctrl+l", "list", "List Episodes", show=True),
        Binding("ctrl+s", "stats", "Statistics", show=True),
    ]

    is_loading = reactive(False)

    def __init__(self, searcher: TranscriptSearcher):
        super().__init__()
        self.searcher = searcher
        self.loading_widget = None

    def compose(self) -> ComposeResult:
        """Create child widgets for the app."""
        yield Header(show_clock=True)

        # Status bar
        status_text = f"📚 {len(self.searcher.transcripts)} episodes loaded | "
        if self.searcher.cached_content:
            status_text += "⚡ Cache active | "
        status_text += "Gemini 2.5 Flash"
        yield Static(status_text, id="status-bar")

        # Chat container
        yield ChatContainer(id="chat-container")

        # Input container
        with Vertical(id="input-container"):
            yield Input(
                placeholder="Ask anything about the transcripts...",
                id="chat-input"
            )

        yield Footer()

    def on_mount(self) -> None:
        """Called when app starts."""
        # Add welcome message
        chat_container = self.query_one("#chat-container")
        welcome_text = f"""# Welcome to Transcript Chat! 🎙️

I have access to **{len(self.searcher.transcripts)} podcast episode transcripts**.

**Quick commands:**
- `Ctrl+L` - List all episodes
- `Ctrl+S` - Show statistics
- `Ctrl+R` - Reset conversation
- `Ctrl+C` - Quit

Ask me anything about the transcripts, and I'll search through them all!
"""
        chat_container.mount(Message(welcome_text, is_user=False))

        # Focus the input
        self.query_one("#chat-input").focus()

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        """Handle when user submits input."""
        query = event.value.strip()

        if not query:
            return

        # Clear input
        event.input.value = ""

        # Handle special commands
        if query.lower() in ['quit', 'exit', 'q']:
            self.action_quit()
            return

        if query.lower() == 'list':
            self.action_list()
            return

        if query.lower() == 'stats':
            self.action_stats()
            return

        if query.lower() == 'reset':
            self.action_reset()
            return

        # Add user message to chat
        chat_container = self.query_one("#chat-container")
        user_msg = Message(query, is_user=True)
        await chat_container.mount(user_msg)
        chat_container.scroll_end(animate=False)

        # Add loading indicator
        self.loading_widget = LoadingIndicator()
        await chat_container.mount(self.loading_widget)
        chat_container.scroll_end(animate=False)
        self.is_loading = True

        # Get AI response in background thread
        def get_response():
            try:
                # Use non-streaming mode for TUI
                response = self.searcher.chat(query, stream=False)

                # Schedule UI update on main thread
                self.call_from_thread(self.display_response, response)
            except Exception as e:
                error_msg = f"Error: {str(e)}"
                self.call_from_thread(self.display_response, error_msg)

        # Start background thread
        thread = Thread(target=get_response, daemon=True)
        thread.start()

    def display_response(self, response: str) -> None:
        """Display AI response (called from background thread)."""
        chat_container = self.query_one("#chat-container")

        # Remove loading indicator
        if self.loading_widget:
            self.loading_widget.remove()
            self.loading_widget = None
        self.is_loading = False

        # Add AI response
        if response:
            ai_msg = Message(response, is_user=False)
            chat_container.mount(ai_msg)
        else:
            error_msg = Message("No response generated.", is_user=False)
            chat_container.mount(error_msg)

        chat_container.scroll_end(animate=True)

        # Refocus input
        self.query_one("#chat-input").focus()

    def action_reset(self) -> None:
        """Reset conversation context."""
        self.searcher.reset_conversation()
        chat_container = self.query_one("#chat-container")
        chat_container.mount(
            Message("✓ Conversation context has been reset.", is_user=False)
        )
        chat_container.scroll_end(animate=True)

    def action_list(self) -> None:
        """List all episodes."""
        episodes_text = "# Loaded Episodes\n\n"
        for idx, transcript in enumerate(self.searcher.transcripts, 1):
            file_size_kb = transcript.get('file_size', 0) / 1024
            word_count = len(transcript.get('content', '').split())
            episodes_text += f"**{idx}.** {transcript['filename']}\n"
            episodes_text += f"   *Size: {file_size_kb:.1f} KB | Words: {word_count:,}*\n\n"

        chat_container = self.query_one("#chat-container")
        chat_container.mount(Message(episodes_text, is_user=False))
        chat_container.scroll_end(animate=True)

    def action_stats(self) -> None:
        """Show transcript statistics."""
        total_episodes = len(self.searcher.transcripts)
        total_size = sum(t.get('file_size', 0) for t in self.searcher.transcripts)
        total_words = sum(len(t.get('content', '').split()) for t in self.searcher.transcripts)
        avg_words = total_words // total_episodes if total_episodes else 0

        stats_text = f"""# Transcript Statistics

- **Total episodes:** {total_episodes}
- **Total size:** {total_size / (1024 * 1024):.2f} MB
- **Total words:** {total_words:,}
- **Average words/episode:** {avg_words:,}
"""

        chat_container = self.query_one("#chat-container")
        chat_container.mount(Message(stats_text, is_user=False))
        chat_container.scroll_end(animate=True)

    def action_quit(self) -> None:
        """Quit the application."""
        self.exit()


def main():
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
    print('Initializing transcript searcher...')
    searcher = TranscriptSearcher(api_key)

    # Load transcripts
    if not searcher.load_transcripts(transcripts_dir):
        print('No transcripts found. Exiting.')
        sys.exit(1)

    # Upload to Gemini
    if not searcher.upload_transcripts_to_gemini():
        print('Failed to upload transcripts. Exiting.')
        sys.exit(1)

    # Run the TUI app
    app = TranscriptChatApp(searcher)
    try:
        app.run()
    finally:
        # Cleanup (keep uploaded files by default)
        searcher.cleanup(delete_files=False)


if __name__ == '__main__':
    main()
