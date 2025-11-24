
#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
MiniGit (Versión Reducida)
--------------------------
Comandos implementados:
 - init
 - add <archivo> [<archivo2> ...]
 - commit -m "<mensaje>"
 - restore <id>

Estructura:
 .minigit/
   commits/     : metadatos de commits (JSON)
   objects/     : blobs de archivo versionados (deduplicados por SHA-256)
   HEAD         : último commit id (texto plano)
   index.json   : área de preparación (staging)
   seq.json     : contador para generar IDs de commit monotónicos

Autor: M365 Copilot (para Carlos Mauricio Caicedo Diago)
"""

from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
from datetime import datetime, timezone
import shutil
import sys
from typing import Dict, List, Optional, Tuple

# Constantes del sistema MiniGit
MINIGIT_DIR = Path(".minigit")
COMMITS_DIR = MINIGIT_DIR / "commits"
OBJECTS_DIR = MINIGIT_DIR / "objects"
HEAD_FILE = MINIGIT_DIR / "HEAD"
INDEX_FILE = MINIGIT_DIR / "index.json"
SEQ_FILE = MINIGIT_DIR / "seq.json"

# Utilidades básicas

def _ensure_init_exists() -> None:
    """Verifica que el repositorio esté inicializado."""
    if not MINIGIT_DIR.exists() or not COMMITS_DIR.exists() or not OBJECTS_DIR.exists():
        raise SystemExit("Error: El repositorio no está inicializado. Ejecuta: minigit.py init")

def _is_inside_minigit(path: Path) -> bool:
    try:
        return MINIGIT_DIR in path.resolve().parents or path.resolve() == MINIGIT_DIR
    except Exception:
        return False

def _normalize_relpath(path: Path) -> Path:
    """Normaliza la ruta relativa (desde la raíz actual)."""
    path = Path(path).resolve()
    repo_root = Path.cwd().resolve()
    try:
        rel = path.relative_to(repo_root)
    except ValueError:
        raise SystemExit(f"Error: El archivo '{path}' debe estar dentro del repositorio (directorio actual).")
    return rel

def _read_json(path: Path, default):
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)

def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

def _compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

# Inicialización

def cmd_init(args) -> None:
    """Crea la estructura base del repositorio MiniGit."""
    MINIGIT_DIR.mkdir(exist_ok=True)
    COMMITS_DIR.mkdir(parents=True, exist_ok=True)
    OBJECTS_DIR.mkdir(parents=True, exist_ok=True)

    # HEAD vacío (sin commit aún)
    if not HEAD_FILE.exists():
        HEAD_FILE.write_text("", encoding="utf-8")

    # Índice vacío (staging)
    if not INDEX_FILE.exists():
        _write_json(INDEX_FILE, {"version": 1, "staged": {}})

    # Secuencia de IDs de commit
    if not SEQ_FILE.exists():
        _write_json(SEQ_FILE, {"next": 1})

    print("MiniGit inicializado correctamente.")

# Staging (add)

def _stage_add_file(relpath: Path) -> None:
    """Añade un archivo al área de preparación."""
    # Validaciones
    if _is_inside_minigit(relpath):
        raise SystemExit("Error: No se puede añadir nada dentro de '.minigit/'.")
    abs_path = Path.cwd() / relpath
    if not abs_path.exists() or not abs_path.is_file():
        raise SystemExit(f"Error: El archivo '{relpath}' no existe o no es un archivo regular.")

    # Metadatos
    sha = _compute_sha256(abs_path)
    stat = abs_path.stat()
    staged = _read_json(INDEX_FILE, {"version": 1, "staged": {}})

    # Actualiza/añade entrada
    staged["staged"][str(relpath)] = {
        "sha256": sha,
        "size": stat.st_size,
        "mtime": stat.st_mtime,
    }
    _write_json(INDEX_FILE, staged)
    print(f"Añadido a staging: {relpath} ({sha[:12]}...)")

def cmd_add(args) -> None:
    _ensure_init_exists()
    if not args.files:
        raise SystemExit("Uso: minigit.py add <archivo> [<archivo2> ...]")
    for f in args.files:
        rel = _normalize_relpath(Path(f))
        _stage_add_file(rel)

# Commit

def _next_commit_id() -> str:
    seq = _read_json(SEQ_FILE, {"next": 1})
    cid = seq["next"]
    seq["next"] = cid + 1
    _write_json(SEQ_FILE, seq)
    return str(cid)

def _head() -> Optional[str]:
    if not HEAD_FILE.exists():
        return None
    content = HEAD_FILE.read_text(encoding="utf-8").strip()
    return content or None

def _set_head(commit_id: str) -> None:
    HEAD_FILE.write_text(str(commit_id), encoding="utf-8")

def _ensure_object_exists(abs_src: Path, sha256: str, rel_path: Path) -> str:
    """
    Garantiza que el objeto con dicho hash exista en objects/.
    Devuelve el nombre del archivo objeto.
    """
    # Sanitiza el nombre original para incluirlo en el objeto
    safe_name = "__".join(str(rel_path).split(os.sep))
    obj_name = f"{sha256}__{safe_name}"
    obj_path = OBJECTS_DIR / obj_name

    if not obj_path.exists():
        # Copia contenido
        shutil.copy2(abs_src, obj_path)
    return obj_name

def cmd_commit(args) -> None:
    _ensure_init_exists()
    # Lee staging
    index = _read_json(INDEX_FILE, {"version": 1, "staged": {}})
    staged = index.get("staged", {})
    if not staged:
        raise SystemExit("No hay archivos en staging. Usa: minigit.py add <archivo>")

    message = args.message
    if not message or not message.strip():
        raise SystemExit("Debes especificar un mensaje de commit con -m \"mensaje\".")

    # Build commit
    commit_id = _next_commit_id()
    parent = _head()
    timestamp = _now_iso()
    files_meta = []

    for rel_str, meta in staged.items():
        rel = Path(rel_str)
        abs_src = Path.cwd() / rel
        if not abs_src.exists():
            print(f"Advertencia: '{rel}' ya no existe. Será omitido en el commit.")
            continue

        sha = _compute_sha256(abs_src)
        obj_name = _ensure_object_exists(abs_src, sha, rel)
        files_meta.append({
            "path": rel_str,
            "object": obj_name,
            "sha256": sha,
        })

    if not files_meta:
        raise SystemExit("No hay archivos válidos para commitear (posiblemente fueron eliminados).")

    commit_doc = {
        "id": commit_id,
        "message": message,
        "timestamp": timestamp,
        "parent": parent,
        "files": files_meta,
    }

    # Escribe commit
    commit_path = COMMITS_DIR / f"{commit_id}.json"
    _write_json(commit_path, commit_doc)
    _set_head(commit_id)

    # Limpia staging
    _write_json(INDEX_FILE, {"version": 1, "staged": {}})

    print(f"Commit {commit_id} creado. Mensaje: {message}")

# Restore

def cmd_restore(args) -> None:
    _ensure_init_exists()
    commit_id = args.commit_id
    commit_path = COMMITS_DIR / f"{commit_id}.json"
    if not commit_path.exists():
        raise SystemExit(f"No existe el commit con id '{commit_id}'.")

    commit_doc = _read_json(commit_path, {})
    files = commit_doc.get("files", [])
    if not files:
        print(f"Commit {commit_id} no tiene archivos.")
        return

    restored_count = 0
    for fmeta in files:
        rel = Path(fmeta["path"])
        obj_name = fmeta["object"]
        sha_expected = fmeta["sha256"]

        obj_path = OBJECTS_DIR / obj_name
        if not obj_path.exists():
            print(f"Advertencia: Objeto faltante '{obj_name}'. Omitido.")
            continue

        # Asegura que el directorio destino exista
        dest = Path.cwd() / rel
        dest.parent.mkdir(parents=True, exist_ok=True)

        shutil.copy2(obj_path, dest)

        # Verifica integridad restaurada (opcional)
        sha_restored = _compute_sha256(dest)
        if sha_restored != sha_expected:
            print(f"Advertencia: SHA distinto tras restaurar '{rel}'. Esperado {sha_expected[:12]}..., obtenido {sha_restored[:12]}...")
        else:
            print(f"Restaurado: {rel} ({sha_expected[:12]}...)")
        restored_count += 1

    print(f"Restore completo. Archivos restaurados: {restored_count}")

# CLI / Parser

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="minigit.py",
        description="MiniGit (versión reducida): init, add, commit, restore",
    )
    sub = p.add_subparsers(dest="command")

    sp_init = sub.add_parser("init", help="Inicializa el repositorio MiniGit (.minigit)")
    sp_init.set_defaults(func=cmd_init)

    sp_add = sub.add_parser("add", help="Añade archivos al área de preparación (staging)")
    sp_add.add_argument("files", nargs="+", help="Rutas de archivos a añadir")
    sp_add.set_defaults(func=cmd_add)

    sp_commit = sub.add_parser("commit", help="Crea un commit con los archivos en staging")
    sp_commit.add_argument("-m", "--message", required=True, help="Mensaje del commit")
    sp_commit.set_defaults(func=cmd_commit)

    sp_restore = sub.add_parser("restore", help="Restaura los archivos a una versión anterior por id de commit")
    sp_restore.add_argument("commit_id", help="ID del commit a restaurar")
    sp_restore.set_defaults(func=cmd_restore)

    return p

def main(argv: Optional[List[str]] = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.command:
        parser.print_help()
        return

    # Ejecuta comando
    args.func(args)

if __name__ == "__main__":
    main()
