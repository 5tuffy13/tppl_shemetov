import sys
from pathlib import Path

# Каталог проекта добавляется в конец sys.path, чтобы тесты находили main.py
# при запуске из любого каталога и не подменяли одноимённые модули других работ.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.append(str(PROJECT_ROOT))
