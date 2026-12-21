"""Add / remove the Pip PermissionRequest hook in Claude Code settings.json.

python -m pipbridge.install [--uninstall] [--settings PATH] [--dry-run]

Only our own hook entry (recognised by its URL) is touched; everything else in
settings.json stays as it is. settings.json.pip-backup is written first.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parent.parent
HOOKS_FILE = BRIDGE_DIR / "hooks.json"
DEFAULT_SETTINGS = Path(os.path.expanduser("~/.claude/settings.json"))
EVENT = "PermissionRequest"
MARKER = "127.0.0.1:8770/permission"


def our_group() -> dict:
    data = json.loads(HOOKS_FILE.read_text(encoding="utf-8"))
    return data["hooks"][EVENT][0]


def _is_ours(hook: object) -> bool:
    return isinstance(hook, dict) and MARKER in str(hook.get("command", "")) + str(hook.get("url", ""))


def remove(settings: dict) -> dict:
    s = copy.deepcopy(settings)
    hooks = s.get("hooks")
    if not isinstance(hooks, dict) or not isinstance(hooks.get(EVENT), list):
        return s
    groups = []
    for g in hooks[EVENT]:
        if isinstance(g, dict) and isinstance(g.get("hooks"), list):
            kept = [h for h in g["hooks"] if not _is_ours(h)]
            if not kept and len(kept) != len(g["hooks"]):
                continue  # the group held only our hook
            g = dict(g, hooks=kept)
        groups.append(g)
    if groups:
        hooks[EVENT] = groups
    else:
        del hooks[EVENT]
    if not hooks:
        del s["hooks"]
    return s


def merge(settings: dict, group: dict | None = None) -> dict:
    group = group or our_group()
    current = settings.get("hooks", {}).get(EVENT) if isinstance(settings.get("hooks"), dict) else None
    if isinstance(current, list) and group in current:
        return copy.deepcopy(settings)  # already installed as is
    s = remove(settings)
    hooks = s.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError('"hooks" in settings.json is not an object')
    hooks.setdefault(EVENT, []).append(copy.deepcopy(group))
    return s


def _load(path: Path) -> dict:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: top level is not a JSON object")
    return data


def apply(path: Path, uninstall: bool = False, dry_run: bool = False) -> str:
    before = _load(path)
    after = remove(before) if uninstall else merge(before)
    if after == before:
        return "без изменений"
    if dry_run:
        return json.dumps(after, ensure_ascii=False, indent=2)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup = path.with_name(path.name + ".pip-backup")
        backup.write_bytes(path.read_bytes())
    tmp = path.with_name(path.name + ".pip-tmp")
    tmp.write_text(json.dumps(after, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return "хук удалён" if uninstall else "хук добавлен"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m pipbridge.install")
    p.add_argument("--uninstall", action="store_true", help="remove the Pip hook")
    p.add_argument("--settings", type=Path, default=DEFAULT_SETTINGS, help="settings.json path")
    p.add_argument("--dry-run", action="store_true", help="print the result, write nothing")
    args = p.parse_args(argv)
    try:
        msg = apply(args.settings, uninstall=args.uninstall, dry_run=args.dry_run)
    except (OSError, ValueError) as e:
        print(f"ошибка: {e}", file=sys.stderr)
        return 1
    print(f"{args.settings}: {msg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
