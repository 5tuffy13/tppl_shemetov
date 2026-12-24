import sys
from pathlib import Path

# Каталог работы добавляется в sys.path, чтобы тесты находили main.py
# при запуске из любого каталога и не смешивались с другими заданиями.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.append(str(PROJECT_ROOT))
