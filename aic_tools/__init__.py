"""
ai-context-tools: AI workflow utilities for the AI Context Standard.

Tools:
    aic_tools.notebook         — Read notebook cell outputs from .ipynb JSON (overview, errors, last, grep, images)
    aic_tools.nb_status        — Read notebook execution status (which cells ran)
    aic_tools.runcell          — Execute a notebook cell and print fresh outputs
    aic_tools.widget_snapshot  — Surface ipywidget-rendered figures via sidecar PNGs
    aic_tools.marimo_session   — Read marimo notebook cell outputs from session cache
    aic_tools.edit_lines       — Line-range based file editing (safe for duplicates)
    aic_tools.textedit         — Exactly-one-match, all-or-nothing text replacement (API and JSON command line)
    aic_tools.pdf              — Extract text from PDF files
"""

__version__ = "0.9.1"