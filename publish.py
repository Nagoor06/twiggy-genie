"""Publish this extracted source tree as a new public repository with GitHub CLI."""
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
PUBLIC_FILES = ["README.md", "ARCHITECTURE.md", "WALKTHROUGH.md", "Dockerfile", "render.yaml", ".dockerignore",
                ".gitignore", ".env.example", "requirements.txt", "evaluate.py", "eval-results.json",
                "mcp_demo.py", "publish.py", ".github/workflows/check.yml"]
PATTERNS = ["app/*.py", "app/static/*.svg", "app/static/*.html", "app/static/*.js", "app/static/*.css",
            "app/static/*/*.ttf", "app/static/*/OFL.txt", "data/*.json", "data/README.md", "tests/*.py"]


def source_files():
    filenames = {Path(path) for path in PUBLIC_FILES}
    for pattern in PATTERNS:
        filenames.update(p.relative_to(ROOT) for p in ROOT.glob(pattern))
    for name in sorted(filenames):
        path = ROOT / name
        if not path.is_file() or path.resolve() != path:
            raise SystemExit(f"Missing or linked source file: {name}")
        yield name


def run(*args, cwd=None):
    return subprocess.run(args, check=True, cwd=cwd, text=True, stdout=subprocess.PIPE).stdout.strip()


def publish():
    if not all(shutil.which(tool) for tool in ["git","gh"]):
        raise SystemExit("Install Git and GitHub CLI, then sign in with gh auth login.")
    login = run("gh","api","user","--jq",".login")
    target = f"{login}/twiggy-genie"
    with tempfile.TemporaryDirectory() as d:
        for name in source_files():
            out = Path(d) / name
            out.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT / name, out)
        run("git","init","--initial-branch=main",cwd=d)
        run("git","add",".",cwd=d)
        print(run("git","diff","--cached","--stat",cwd=d))
        if input(f"Create public GitHub repo {target} with these files? Type yes: ").strip() != "yes":
            return
        run("git","-c",f"user.name={login}","-c",f"user.email={login}@users.noreply.github.com",
            "commit","-m","Build Twiggy Genie commerce, MCP server and chat",cwd=d)
        print(run("gh","repo","create",target,"--public","--source=.","--push",
                  "--description","Food ordering through a user-scoped MCP server and streaming Genie chat",cwd=d))
        print(run("gh","repo","view",target,"--json","url,visibility,defaultBranchRef"))
        print(f"Review the free demo on Render: https://render.com/deploy?repo=https://github.com/{target}")


if __name__ == "__main__":
    publish()
