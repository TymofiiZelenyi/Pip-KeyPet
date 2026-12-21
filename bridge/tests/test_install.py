import json

from pipbridge import install

OTHER = {
    "model": "opus",
    "permissions": {"allow": ["Bash(ls)"]},
    "hooks": {
        "PermissionRequest": [
            {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo other"}]}
        ],
        "Stop": [{"hooks": [{"type": "command", "command": "say done"}]}],
    },
}


def write(p, data):
    p.write_text(json.dumps(data, indent=2))


def read(p):
    return json.loads(p.read_text())


def ours(data):
    return [
        h
        for g in data.get("hooks", {}).get("PermissionRequest", [])
        for h in g["hooks"]
        if install.MARKER in h.get("command", "")
    ]


def test_merge_keeps_others_and_backs_up(tmp_path):
    p = tmp_path / "settings.json"
    write(p, OTHER)
    original = p.read_text()
    assert install.main(["--settings", str(p)]) == 0
    d = read(p)
    assert len(ours(d)) == 1
    assert d["model"] == "opus" and d["permissions"] == OTHER["permissions"]
    assert d["hooks"]["Stop"] == OTHER["hooks"]["Stop"]
    assert OTHER["hooks"]["PermissionRequest"][0] in d["hooks"]["PermissionRequest"]
    assert (tmp_path / "settings.json.pip-backup").read_text() == original
    h = ours(d)[0]
    assert h["type"] == "command" and h["timeout"] == 70


def test_idempotent(tmp_path):
    p = tmp_path / "settings.json"
    write(p, OTHER)
    install.main(["--settings", str(p)])
    first = p.read_text()
    assert install.apply(p) == "без изменений"
    install.main(["--settings", str(p)])
    assert p.read_text() == first
    assert len(ours(read(p))) == 1


def test_uninstall_removes_only_ours(tmp_path):
    p = tmp_path / "settings.json"
    write(p, OTHER)
    install.main(["--settings", str(p)])
    install.main(["--settings", str(p), "--uninstall"])
    assert read(p) == OTHER
    assert install.apply(p, uninstall=True) == "без изменений"


def test_fresh_file_and_full_uninstall(tmp_path):
    p = tmp_path / "sub" / "settings.json"
    install.main(["--settings", str(p)])
    d = read(p)
    assert d == json.loads(install.HOOKS_FILE.read_text())
    assert not (tmp_path / "sub" / "settings.json.pip-backup").exists()
    install.main(["--settings", str(p), "--uninstall"])
    assert read(p) == {}


def test_shared_group_keeps_neighbour(tmp_path):
    p = tmp_path / "settings.json"
    hook = json.loads(install.HOOKS_FILE.read_text())["hooks"]["PermissionRequest"][0]["hooks"][0]
    write(p, {"hooks": {"PermissionRequest": [{"matcher": "*", "hooks": [hook, {"type": "command", "command": "x"}]}]}})
    install.main(["--settings", str(p), "--uninstall"])
    assert read(p) == {"hooks": {"PermissionRequest": [{"matcher": "*", "hooks": [{"type": "command", "command": "x"}]}]}}


def test_invalid_json_untouched(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text("{oops")
    assert install.main(["--settings", str(p)]) == 1
    assert p.read_text() == "{oops"
