from pipbridge import proto


def test_escape_roundtrip():
    s = "a\\b\tc\nd \\t literal"
    e = proto.escape(s)
    assert "\t" not in e and "\n" not in e
    assert e == "a\\\\b\\tc\\nd \\\\t literal"
    assert proto.unescape(e) == s


def test_encode_parse_line():
    line = proto.encode_line("ask", 7, "проект", "Bash", "echo 'a\tb'\nls \\")
    assert line.endswith("\n") and line.count("\n") == 1
    assert line.count("\t") == 4
    assert proto.parse_line(line) == ["ask", "7", "проект", "Bash", "echo 'a\tb'\nls \\"]


def test_parse_replies():
    assert proto.parse_line("@hello\t1\t1.2.0\t1") == ["@hello", "1", "1.2.0", "1"]
    assert proto.parse_line("@ans\t3\tallow\r\n") == ["@ans", "3", "allow"]
    assert proto.parse_line("") == []


def test_chunks_cyrillic_boundary():
    # "ask\t1\tp\tBash\t" is 13 bytes, then 2-byte letters: byte 180 falls mid-letter
    line = proto.encode_line("ask", 1, "p", "Bash", "ж" * 150)
    data = line.encode()
    assert len(data) > 180
    chunks = proto.chunk_bytes(data, 180)
    assert all(1 <= len(c) <= 180 for c in chunks)
    assert b"".join(chunks) == data
    for c in chunks:  # never cut inside a letter
        c.decode("utf-8")
    assert len(chunks[0]) < 180  # backed off one byte


def test_assembler_reassembles_any_split():
    line = proto.encode_line("@ans", 12, "deny") + proto.encode_line("@seen", "Привет мир")
    data = line.encode()
    for cut in range(1, len(data)):
        asm = proto.LineAssembler()
        got = asm.feed(data[:cut]) + asm.feed(data[cut:])
        assert got == ["@ans\t12\tdeny", "@seen\tПривет мир"], cut


def test_assembler_byte_by_byte_and_chunks():
    text = "ж" * 200
    data = proto.encode_line("@x", text).encode()
    asm = proto.LineAssembler()
    out = []
    for c in proto.chunk_bytes(data, 180):
        out += asm.feed(c)
    assert proto.parse_line(out[0]) == ["@x", text]


def test_summary_rules():
    assert proto.summarize("Bash", {"command": "git status"}) == "git status"
    assert proto.summarize("Edit", {"file_path": "/a/b/main.c"}) == "main.c"
    assert proto.summarize("Write", {"file_path": "/x/отчёт.md"}) == "отчёт.md"
    assert proto.summarize("NotebookEdit", {"notebook_path": "/n/a.ipynb"}) == "a.ipynb"
    assert proto.summarize("WebFetch", {"url": "https://docs.example.com/x?y=1"}) == "docs.example.com"
    assert proto.summarize("mcp__github__create_issue", {}) == "github: create_issue"
    assert proto.summarize("Glob", {"pattern": "*"}) == "Glob"


def test_summary_cut_and_sanitize():
    s = proto.summarize("Bash", {"command": "echo " + "я" * 500})
    assert len(s) == proto.SUMMARY_MAX
    assert s.endswith("… (обрезано)")
    assert proto.summarize("Bash", {"command": "echo 🚀 готово ✅"}) == "echo  готово"
    assert proto.summarize("Bash", {"command": "🚀"}) == "Bash"


def test_project_name():
    assert proto.project_name("/Users/x/Pip-KeyPet/") == "Pip-KeyPet"
    p = proto.project_name("/x/" + "очень-длинное-имя-проекта-тут")
    assert len(p) == 24 and p.endswith("…")
    assert proto.project_name(None) == "?"
