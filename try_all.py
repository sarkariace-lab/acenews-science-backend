"""Only on this branch: the whole nightly job for tomorrow without a light model, as on a night when
the news has used them up. Writes nothing."""
import os, sys, time
os.environ["GEMINI_MODEL"] = "gemini-3.8-flash"
from factbot import ai
ai.MODEL_FALLBACKS[:] = [ai.CAREFUL]
import main
sys.argv = ["main.py", "--dry-run", "--date", "2026-12-29"]
began = time.time()
code = main.main()
print("=====", code, round(time.time() - began), "seconds, reserve", round(ai._spent))
sys.exit(code)
