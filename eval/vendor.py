"""The only file that imports from vendor/. Nothing here writes to it."""

import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).parent.parent
VENDOR = ROOT / "vendor/medagentbenchv2/medagentbench_v2"
TASK_DIR = VENDOR / "src/MedAgentBench/data/medagentbench"

MODEL = "gpt-4.1"
PROMPT = VENDOR / "src/prompts/new_system.txt"

sys.dont_write_bytecode = True  # no __pycache__ inside vendor/
sys.path.insert(0, str(VENDOR))
load_dotenv(VENDOR / ".env")  # OPENAI_API_KEY
load_dotenv(ROOT / ".env")  # LANGSMITH_API_KEY, only needed for --langsmith

import src.agent as medagent  # noqa: E402
from src.medagentbenchevals import new_refsol, refsol  # noqa: E402
from src.tool.base import Tool  # noqa: E402
from src.wrapper import ChatHistoryItem, MedAgentBenchWrapper, TaskResult  # noqa: E402

# The graders print debug lines for every task; silence them.
refsol.print = new_refsol.print = lambda *args, **kwargs: None
