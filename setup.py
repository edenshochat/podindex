"""
Setup script for py2app to create macOS app bundle.
Usage: python3 setup.py py2app
"""
from setuptools import setup

APP = ['search_transcripts_gui.py']
DATA_FILES = [
    ('', ['gemini_citation_scorer.py']),  # Include as data file
]
OPTIONS = {
    'argv_emulation': False,
    'iconfile': None,  # Add path to .icns file if you have one
    'plist': {
        'CFBundleName': 'Transcript Chat',
        'CFBundleDisplayName': 'Transcript Chat',
        'CFBundleIdentifier': 'com.transcriptchat.app',
        'CFBundleVersion': '1.0.0',
        'CFBundleShortVersionString': '1.0.0',
        'NSHighResolutionCapable': True,
        'LSMinimumSystemVersion': '10.13',
    },
    'packages': [
        'google',
        'google.genai',
        'google.auth',
        'dotenv',
        'pydantic',
        'pydantic_core',
        'httpx',
        'httpcore',
        'anyio',
        'certifi',
        'idna',
        'sniffio',
        'h11',
        'typing_extensions',
    ],
    'includes': [
        'tkinter',
        'tkinter.scrolledtext',
        'tkinter.messagebox',
        'tkinter.ttk',
        'tkinter.filedialog',
    ],
    'excludes': [
        'matplotlib', 'numpy', 'pandas', 'scipy', 'PIL',
        'IPython', 'jupyter', 'notebook', 'pytest',
        'black', 'blib2to3', 'sphinx', 'docutils',
        'zmq', 'tornado', 'jedi', 'parso',
        'test', 'tests', 'unittest',
    ],
    'site_packages': True,
}

setup(
    name='Transcript Chat',
    app=APP,
    data_files=DATA_FILES,
    options={'py2app': OPTIONS},
    setup_requires=['py2app'],
)
