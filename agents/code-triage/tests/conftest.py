"""Shared pytest fixtures/config for code-triage agent unit tests.

These tests must run without any real credentials or paid cloud services
(no live AWS Bedrock, Azure Anthropic, GitHub, or MCP server calls). This
file ensures:

1. The ``src`` package is importable regardless of the current working
   directory pytest is invoked from.
2. Required environment variables have safe dummy values *before* any
   ``src.config`` import happens, so module-level config loading and
   ``validate_config()`` do not depend on a real ``.env`` file or secrets.
"""

import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

os.environ.setdefault("LLM_MODE", "AWS_BEDROCK")
os.environ.setdefault("BEDROCK_API_KEY", "test-bedrock-key")
os.environ.setdefault("GITHUB_TOKEN", "test-github-token")
os.environ.setdefault("AWS_REGION", "us-east-1")
os.environ.setdefault("GITHUB_MCP_URL", "https://example.invalid/mcp")
