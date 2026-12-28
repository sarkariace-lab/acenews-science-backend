"""Only on this branch: compares the published stories of 28 December with their sources again, with the
reserve model, and shows what it would change. Writes nothing."""
import os, sys, time
os.environ["GEMINI_MODEL"] = "gemini-3.8-flash"
from factbot import ai
ai.MODEL_FALLBACKS[:] = [ai.CAREFUL]
ai._refused[ai.CAREFUL] = 9
import main
sys.argv = ["main.py", "--check-texts", "--dry-run", "--date", "2026-12-28"]
began = time.time()
code = main.main()
print("=====", code, round(time.time() - began), "seconds")
sys.exit(code)
