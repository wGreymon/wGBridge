"""Package the skill with its runtime; include only public repository files."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]


def build(destination):
    files = {
        "SKILL.md": "skills/wgbridge/SKILL.md",
        "agents/openai.yaml": "skills/wgbridge/agents/openai.yaml",
        "references/LICENSE": "LICENSE",
        "references/THIRD_PARTY_NOTICES.md": "THIRD_PARTY_NOTICES.md",
        "references/README.md": "README.md",
        "references/ROADMAP.md": "ROADMAP.md",
        "references/examples/config.example.json": "examples/config.example.json",
        "references/examples/pilot.example.json": "examples/pilot.example.json",
        "references/examples/agent.py": "examples/agent.py",
        "scripts/bin/wgbridge": "bin/wgbridge",
        "scripts/bin/wgbridge-proxy": "bin/wgbridge-proxy",
    }
    for module in ("__init__", "__main__", "adapters", "cli", "config", "demo",
                   "lark", "native", "proxy", "router", "store", "team"):
        files[f"scripts/wgbridge/{module}.py"] = f"wgbridge/{module}.py"

    for asset in ("host.cjs", "package.json", "package-lock.json"):
        files["scripts/wgbridge/channel/" + asset] = "wgbridge/channel/" + asset

    destination.parent.mkdir(exist_ok=True, parents=True)
    with ZipFile(destination, "w") as archive:
        for name, path in sorted(files.items()):
            info = ZipInfo("wgbridge/" + name)
            info.create_system = 3
            info.external_attr = (0o100755 if name.startswith("scripts/bin/") else 0o100644) << 16
            archive.writestr(info, (ROOT / path).read_bytes(), compress_type=ZIP_DEFLATED)
    return destination


if __name__ == "__main__":
    print(build(ROOT / "dist" / "wgbridge-skill.zip"))
