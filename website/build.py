"""Build the two static versions of bit.mbu.ltd. No third party dependencies."""
import argparse
from html import escape
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
REPO = "https://github.com/gfushilu07-arch/sunbit"
SAMPLES = ("hello", "slice", "sum", "rect")
SETUP = """git clone https://github.com/gfushilu07-arch/sunbit.git
cd sunbit
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release --target bit
"""
PROJECT = """bit version
bit init hello
cd hello
bit check --locked --offline
bit run --locked --offline"""
PLATFORMS = {
    "macos": ("macOS", "[[先安装 Xcode 命令行工具。|Install the Xcode Command Line Tools first.]]"),
    "linux": ("Linux", "[[还需 OpenSSL 开发包，Ubuntu 上安装 libssl-dev。|Install OpenSSL headers, such as libssl-dev on Ubuntu.]]"),
    "windows": ("Windows", "[[安装 MSVC 和 Windows SDK，使用 Visual Studio 的开发者 PowerShell。|Use Visual Studio Developer PowerShell with MSVC and the Windows SDK.]]"),
}


def check_examples(compiler):
    with tempfile.TemporaryDirectory() as tmp:
        for name in SAMPLES:
            src = HERE / "examples" / f"{name}.goose"
            test = Path(tmp) / src.name
            shutil.copyfile(src, test)
            for args in (["format", "--check"], ["check", "--offline"], ["run", "--offline"]):
                result = subprocess.run([compiler, *args, test.name], cwd=tmp, capture_output=True,
                                        text=True, encoding="utf-8", timeout=40)
                expected = src.with_suffix(".out").read_text(encoding="utf-8") if args[0] == "run" else ""
                if result.returncode or result.stdout != expected or result.stderr:
                    raise ValueError(f"{name} {args}: {result}")


def highlight(text):
    """Highlight the fixed snippets without changing their copyable contents."""
    tokens = re.compile(
        r'(?P<string>"[^"]*"|\'[^\']*\')|(?P<kw>\b(?:fn|let|var|struct|for|in|return|import)\b)'
        r'|(?P<type>\b(?:i64|Rect)\b)|(?P<fn>\b\w+(?=\())|(?P<num>\b\d+\b)')
    parts = []
    cursor = 0
    for match in tokens.finditer(text):
        parts.append(escape(text[cursor:match.start()]))
        parts.append(f'<span class="{match.lastgroup}">{escape(match.group())}</span>')
        cursor = match.end()
    return ''.join(parts) + escape(text[cursor:])


def block(title, code, output=""):
    result = ""
    if output:
        result = f"""<div class="result"><span>[[运行结果|Output]]</span>
          <samp translate="no">{escape(output.strip())}</samp></div>"""
    return f"""<div class="editor">
      <div class="filename"><span>{title}</span>
        <button type="button" class="copy">@@copy@@[[复制|Copy]]</button>
      </div>
      <pre tabindex="0"><code translate="no">{code}</code></pre>{result}
    </div>"""


def example(name):
    src = HERE / "examples" / f"{name}.goose"
    code = highlight(src.read_text(encoding="utf-8").rstrip())
    example = block(src.name, code, src.with_suffix(".out").read_text(encoding="utf-8"))
    return f"""<div data-example="{name}">{example}
      <p class="caption">[[保存为 <code>{src.name}</code> 后，在终端运行|Save as <code>{src.name}</code> and run]] <code>bit run {src.name}</code></p>
    </div>"""


def install(os_name):
    label, note = PLATFORMS[os_name]
    windows = os_name == "windows"
    path = r'$env:Path = "$PWD\build\Release;$env:Path"' if windows else 'export PATH="$PWD/build:$PATH"'
    body = block(label + (" · PowerShell" if windows else " · Shell"), escape(SETUP + path + "\ncd ..\n\n" + PROJECT))
    return f'<div data-os="{os_name}"><p class="note">{note}</p>{body}</div>'


def page(lang):
    text = (HERE / "index.html").read_text(encoding="utf-8")
    for key, value in {
        "LANG": lang, "PATH": "/" if lang == "zh-Hans" else "/en/",
        "REPO": REPO, "RUN": REPO + "/actions/runs/49773690542",
        "EXAMPLES": "\n".join(map(example, SAMPLES)),
        "INSTALL": "\n".join(map(install, PLATFORMS)),
    }.items():
        text = text.replace(f"@{key}@", value)
    text = re.sub(r"\[\[(.*?)\|(.*?)\]\]", lambda m: m[1 if lang == "zh-Hans" else 2], text)
    text = re.sub(r"@@([a-z]+)@@", r'<svg class="icon" aria-hidden="true"><use href="#\1"/></svg>', text)
    if "[[" in text or re.search(r"@\w+@", text):
        raise ValueError("unexpanded template")
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="empty web root")
    parser.add_argument("--bit", type=Path, help="check each displayed example with this compiler")
    args = parser.parse_args()
    if args.bit:
        check_examples(args.bit.resolve())
    root = args.out
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        parser.error("use an empty output directory")
    for name in ("style.css", "site.js"):
        shutil.copyfile(HERE / name, root / name)
    (root / "assets").mkdir()
    for asset in (HERE / "assets").iterdir():
        if asset.suffix in (".svg", ".webp", ".woff2", ".txt") and not asset.name.startswith("."):
            shutil.copyfile(asset, root / "assets" / asset.name)
    for locale, directory in (("zh-Hans", root), ("en", root / "en")):
        directory.mkdir(exist_ok=True)
        (directory / "index.html").write_text(page(locale), encoding="utf-8", newline="\n")
    (root / "robots.txt").write_text("User-agent: *\nAllow: /\nSitemap: https://bit.mbu.ltd/sitemap.xml\n")
    (root / "sitemap.xml").write_text(
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        '<url><loc>https://bit.mbu.ltd/</loc></url><url><loc>https://bit.mbu.ltd/en/</loc></url></urlset>\n')


if __name__ == "__main__":
    main()
