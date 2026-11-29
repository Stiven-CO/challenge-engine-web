"""
Copia el motor de Challenge Engine desde el monorepo EdgeStocks a py/engine/.

El motor tiene una sola fuente: EdgeStocks_sistem/Challenge_Engine/engine/. Esta web publica
una copia de los modulos que corren en el navegador (Pyodide) y registra en py/engine/VERSION
el commit de origen, para saber siempre que version del motor esta publicada.

Uso:  python scripts/sync_engine.py [ruta_a_Challenge_Engine]
"""
import shutil
import subprocess
import sys
from pathlib import Path

MODULOS = ["challenge_engine_sim.py", "day_index.py", "synthetic_trades.py", "derivation.py"]

raiz_web = Path(__file__).resolve().parent.parent
origen = Path(sys.argv[1]) if len(sys.argv) > 1 else raiz_web.parent / "EdgeStocks_sistem" / "Challenge_Engine"
origen_engine = origen / "engine"
destino = raiz_web / "py" / "engine"

if not origen_engine.is_dir():
    sys.exit(f"no existe el motor en {origen_engine}")

destino.mkdir(parents=True, exist_ok=True)
for nombre in MODULOS:
    shutil.copy2(origen_engine / nombre, destino / nombre)
(destino / "__init__.py").write_text("", encoding="utf-8")

git = ["git", "-C", str(origen)]
commit = subprocess.run(git + ["log", "-1", "--format=%h %cs", "--", "engine"], capture_output=True, text=True).stdout.strip()
sucio = subprocess.run(git + ["status", "--porcelain", "--", "engine"], capture_output=True, text=True).stdout.strip()
(destino / "VERSION").write_text(f"{commit}{' (con cambios sin commitear)' if sucio else ''}\n", encoding="utf-8")

print(f"motor copiado desde {origen_engine} -> {destino} [{commit}{' + cambios locales' if sucio else ''}]")
