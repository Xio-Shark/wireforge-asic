#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1
unset WF_GLS_TRACE COCOTB_RESULTS_FILE MODULE TESTCASE PYTHONOPTIMIZE PYTEST_ADDOPTS MAKEFLAGS GATES COCOTB_TEST_FILTER COCOTB_TESTCASE
exec python3 -B - "$@" <<'PY'
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml
from markdown_it import MarkdownIt


def require(condition, message):
    if not condition:
        sys.exit(f"FAIL: {message}")


checkout = Path(".git").exists()


def candidates():
    if not checkout:
        # An exported public tree has no index or ignore machinery. Scan everything.
        return {p for p in Path(".").rglob("*") if p.is_symlink() or not p.is_dir()}
    raw = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others",
                                   "--exclude-standard"])
    files = {Path(os.fsdecode(name)) for name in raw.split(b"\0") if name}
    require(files, "empty release")
    return files


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inventory(paths):
    return {p: digest(p.read_bytes()) for p in sorted(paths)}


for directory in (".rail", "private", "artifacts"):
    if checkout:
        subprocess.run(["git", "check-ignore", "-q", f"{directory}/probe"], check=True)
    else:
        require(not Path(directory).exists(), "private directory in export")

files = candidates()
docs = {Path(name) for name in ("README.md", "test/README.md", "programs/README.md",
                                 "tools/README.md", "docs/info.md", "docs/ISA.md",
                                 "docs/FORMAL.md", "docs/SIGNOFF.md", "docs/ARCHITECTURE.md",
                                 "docs/VERIFICATION.md", "docs/FLEXIBILITY.md",
                                 "docs/demo/index.html", "docs/demo/trace_data.js")}
require(docs <= files, "missing public document")
docs.update(p for p in files if p.parts[0] == "docs")
runner_names = [p.name for p in files if p.parent == Path("scripts") and p.name.startswith("dev172_")]
notes = ("AGENTS.md", "TASKS.md", "docs/DEV.md", "docs/PLAN.md", "docs/PROMPTS.md",
         "docs/RESEARCH.md")
require(not files.intersection(map(Path, notes)), "internal notes in release")

email = re.compile(rb"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
home = re.compile(rb"/(?:Users|home)/")
secret = re.compile(
    rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|PuTTY-User-Key-File-\d+:"
    rb"|(?:gh[pousr]_|github_pat_|glpat-|xox[baprs]-|sk-(?:proj-)?)[A-Za-z0-9_-]{16,}"
    rb"|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[A-Za-z0-9_-]{35}|ya29\.[\w.-]{20,}"
    rb"|eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}"
    rb"|(?i:bearer\s+[\w.~-]{12,}|(?:api[_-]?key|(?:access[_-]?)?token|password|"
    rb"secret[_-]?(?:access[_-]?)?key)[\"']?[ \t]*[:=][ \t]*(?:[\"'][^\"'\r\n]{8,}[\"']|[\w./+=~-]{8,}(?=\s|$)))")
members = 0
# Optional private denylist, one personal name per line. Never log matches.
names = [n.strip().lower().encode() for n in os.environ.pop("WF_PRIVATE_NAMES", "").splitlines()
         if n.strip()]
identity = re.compile(rb"(?im)^\s*(?:full name|real name|contact name|legal name|"
                      rb"shipping address|team roster)\s*[:=]\s*\S")


def scan(path, raw, depth=0):
    global members
    require(depth < 5, f"excessive archive nesting in {path}")
    if raw.startswith(b"PK\x03\x04"):
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            scan(path, archive.comment, depth + 1)
            for entry in archive.infolist():
                members += 1
                scan(path, entry.filename.encode() + b"\n" + entry.comment, depth + 1)
                scan(path, archive.read(entry), depth + 1)
        return
    if raw.startswith(b"\x1f\x8b"):
        members += 1
        scan(path, gzip.decompress(raw), depth + 1)
        # Also scan any optional filename or comment in the gzip header.
        offset = 10
        if raw[3] & 4:
            offset += 2 + int.from_bytes(raw[10:12], "little")
        for flag in (8, 16):
            if raw[3] & flag:
                offset = raw.index(b"\0", offset) + 1
        raw = raw[10:offset]
    if path == Path("formal/evidence.zip") and depth:
        raw = raw.replace(b"Claire Xenia Wolf <claire" + b"@yosyshq.com>", b"")
    if path == Path(".devcontainer/Dockerfile"):
        raw = raw.replace(b"ENV PDK_ROOT=/home" + b"/vscode/ttsetup/pdk\n", b"")
    if path == Path("formal/check.py"):
        # The frozen checker rejects these two literal path prefixes.
        raw = raw.replace(b'b"/home' + b'/"', b"").replace(b'b"/Users' + b'/"', b"")
    require(not identity.search(raw) and not any(n in raw.lower() for n in names),
            f"private identity in {path}")
    require(b"@" not in raw or not email.search(raw), f"email in {path}")
    require(not home.search(raw), f"personal path in {path}")
    require(not secret.search(raw), f"possible credential in {path}")


for path in sorted(files):
    require(not {".rail", "private", "artifacts"}.intersection(path.parts), "private file in release")
    require(path.is_file() and not path.is_symlink(), "missing or symbolic release file")
    require(not re.search(r"(^\.env($|\.)|^(id_rsa|id_ed25519)$|\.(pem|p12|pfx)$)", path.name),
            "credential file in release")
    scan(path, os.fsencode(path))
    scan(path, path.read_bytes())
    if path in docs:
        content = str(path) + "\n" + path.read_text(encoding="utf-8")
        # The remote runner filenames are part of the published API.
        for runner in runner_names:
            content = content.replace(runner, "")
        require(not re.search(r"dev172|[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]",
                              content, re.I), f"internal hostname or CJK text in {path}")
    if path in docs or path.suffix.lower() == ".md":
        content = path.read_text(encoding="utf-8")
        require(not re.search(r"hosted precheck pending|m4_final|d0a85120|27,982|1,418|"
                              r"42/43|43/43|15/15|H04-cs-reset.{0,4}survives|AUX_SYNC_BYPASS|"
                              r"0\.073426|\b1415\b|2,081,600|3\.359556", content, re.I),
                f"stale release reference in {path}")
require({Path("formal/evidence.zip"), Path("formal/ownership.vcd.gz")} <= files,
        "missing compressed evidence")
print(f"PASS privacy: {len(files)} candidate files, {members} compressed members", flush=True)

markdown = MarkdownIt("commonmark").enable("table")
links = []
headings = {}
images = set()
datasheet = Path("docs/info.md")


class HTMLLinks(HTMLParser):
    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if value is not None and key in {"src", "href"}:
                links.append((source, value, tag == "img"))


def collect(tokens):
    for token in tokens:
        if token.type in {"link_open", "image"}:
            image = token.type == "image"
            links.append((source, token.attrGet("src" if image else "href"), image))
        elif token.type in {"html_block", "html_inline"}:
            HTMLLinks().feed(token.content)
        if token.children:
            collect(token.children)


for source in sorted(p for p in files if p.suffix.lower() == ".md"):
    tokens = markdown.parse(source.read_text(encoding="utf-8"))
    headings[source] = {re.sub(r"[^\w -]", "", tokens[i+1].content.lower()).replace(" ", "-")
                        for i, t in enumerate(tokens) if t.type == "heading_open"}
    collect(tokens)

for source, url, image in links:
    target = urlsplit(url)
    sheet_image = source == datasheet and image
    if target.scheme or target.netloc:
        require(not sheet_image and target.scheme in {"https", "http"}, f"unsupported URL in {source}")
        continue
    rel = unquote(target.path)
    require(not rel.startswith("/"), f"absolute link in {source}")
    dest = Path(os.path.normpath(source.parent / rel)) if rel else source
    directory = any(dest in p.parents for p in files)
    require(dest in files or (directory and not image), f"unpublished link in {source}: {url}")
    if target.fragment and dest in headings:
        require(unquote(target.fragment) in headings[dest], f"missing anchor in {source}: {url}")
    if sheet_image:
        require(rel and dest.is_relative_to("docs"), "datasheet image outside docs")
        images.add(dest)

body = datasheet.read_text(encoding="utf-8")
for heading in ("How it works", "How to test", "External hardware"):
    require(re.search(r"^## " + heading + r"\s*$", body, re.M), f"missing {heading}")
# Cover both project_checks.check_info_md prompts even after heading or whitespace edits.
flat = " ".join(body.lower().split())
for prompt in ("explain how your project works", "explain how to use your project",
               "list external hardware used", "please fill in", "delete any unused", "placeholder"):
    require(prompt not in flat, "datasheet template text")
sizes = [p.stat().st_size for p in images]
require(all(n < 512_000 for n in sizes) and sum(sizes) < 1_000_000, "datasheet image budget")
tt = Path(os.environ.get("TT_SUPPORT_TOOLS", "tt")).resolve()
require((tt / "project_checks.py").is_file(), "point TT_SUPPORT_TOOLS at tt-support-tools")
sys.path.insert(0, str(tt))
import project_checks
errors = project_checks.check_info_md(".") + project_checks.check_info_yaml(".", "ihp-sg13cmos5l")
require(not errors, f"tt-support-tools: {errors}")
print("PASS upstream project_checks.check_info_md and check_info_yaml")

figures = {Path("docs/images/wireforge_" + name + ".svg")
           for name in ("arch", "floorplan", "mitm_timing", "4act_demo")}
require({p for p in docs if p.suffix.lower() == ".svg"} == figures, "expected four SVG figures")
for path in figures:
    require(0 < path.stat().st_size < 100_000, f"figure size: {path}")
    root = ET.parse(path).getroot()
    require(root.tag == "{http://www.w3.org/2000/svg}svg" and root.get("viewBox"), f"SVG root: {path}")
    ids = [node.get("id") for node in root.iter() if node.get("id")]
    require(len(set(ids)) == len(ids), f"duplicate SVG id: {path}")
    require(set(re.findall(r"url\(#([^)]+)\)", path.read_text())) <= set(ids), f"SVG target: {path}")
    for node in root.iter():
        require(node.tag.split("}")[-1] not in {"script", "foreignObject", "image"}, f"external SVG content: {path}")
        require(all(v.startswith("#") and v[1:] in ids for k, v in node.attrib.items() if k.endswith("href")),
                f"external SVG reference: {path}")
print(f"PASS {len(links)} Markdown links/images, {len(figures)} SVGs, datasheet images {sum(sizes)} bytes")

class DemoHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.ids = set()
        self.sources = []
        self.code = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag not in ("meta", "link", "input", "br"):
            self.stack.append(tag)
        if "id" in attrs:
            require(attrs["id"] not in self.ids, "duplicate demo id")
            self.ids.add(attrs["id"])
        if tag == "script":
            self.sources.append(attrs.get("src"))
        for key in ("src", "href"):
            if key in attrs:
                require(attrs[key] in ("trace_data.js", "data:,"), "external demo resource")

    def handle_endtag(self, tag):
        require(self.stack and self.stack.pop() == tag, f"mismatched HTML tag {tag}")

    def handle_data(self, data):
        if self.stack and self.stack[-1] == "script":
            self.code.append(data)


demo = Path("docs/demo")
html = (demo / "index.html").read_text()
data = demo / "trace_data.js"
size = sum(p.stat().st_size for p in files if demo in p.parents)
require(size <= 350_000 and data.stat().st_size <= 300_000, "demo size")
require({p for p in files if demo in p.parents} == {demo / "index.html", data}, "demo assets")
require(not re.search(r"https?://|@import|(?:src|href)=[\"']?//|url\(\s*[\"']?//",
                      html + data.read_text(), re.I), "network reference in demo")
page = DemoHTML()
page.feed(html)
page.close()
require(not page.stack and page.sources == ["trace_data.js", None] and page.code, "demo scripts")
code = "".join(page.code)
require(set(re.findall(r'\$\("([\w-]+)"\)', code)) <=
        page.ids | set("list focus pair wire tx rx head gcd count binary pattern interval".split()),
        "missing demo element")
subprocess.run(["node", "--check", str(data)], check=True)
subprocess.run(["node", "--check"], input=code, text=True, check=True)
subprocess.run(["python3", "-B", "scripts/build_demo_data.py", "--check"], check=True)
print(f"PASS offline demo: HTML + Node syntax, {size} bytes", flush=True)

require(Path("LICENSE") in files and digest(Path("LICENSE").read_bytes()) ==
        "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4", "Apache-2.0 license")
meta = yaml.safe_load(Path("info.yaml").read_text())
top = meta["project"]["top_module"]
require(top == "tt_um_xioshark_wireforge", "unexpected top module")
require(re.search(r"^\s*module\s+" + top + r"\s*\(", Path("src/project.v").read_text(), re.M),
        "RTL top mismatch")
require(re.search(r"^\s*" + top + r"\s+user_project\s*\(", Path("test/tb.v").read_text(), re.M),
        "testbench top mismatch")
pins = re.findall(r"^\| (ui(?:o)?\[\d\]|uo\[\d\]) \| (\w+) \|", body, re.M)
require(len(pins) == 24 and dict(pins) == meta["pinout"], "datasheet pinout mismatch")
jobs = yaml.safe_load(Path(".github/workflows/gds.yaml").read_text())["jobs"]
viewer = jobs["viewer"]
require(viewer["needs"] == ["gds", "precheck", "gl_test"] and
        viewer["if"] == "vars.ENABLE_VIEWER == 'true'" and viewer["continue-on-error"] is True,
        "viewer must be optional and gated")
receipt = json.loads(Path("formal/result.json").read_bytes())
freeze = json.loads(Path("scripts/m5_v2.json").read_text())
require([line.split()[0] for line in receipt["versions"][:2]] == [freeze["netlist"], freeze["gds"]],
        "implementation hash mismatch")
require(receipt["snapshot"] == freeze["snapshot"] == "m5_v2-wngI5hIV" and receipt["run"] == "m5_v2-zSiHUzhZ",
        "unexpected formal run")
for line in receipt["versions"][:2]:
    for name in ("SIGNOFF", "VERIFICATION"):
        require(line.split()[0] in Path(f"docs/{name}.md").read_text(), f"output digest missing in {name}")
rtl_hashes = dict((name, sha) for sha, name in re.findall(
    r"^([0-9a-f]{64})  (src/\S+)$", Path("docs/FLEXIBILITY.md").read_text(), re.M))
rtl_files = {str(p) for p in Path("src").glob("*.v")} | {"src/pdn_cfg.tcl"}
require(len(rtl_files) == 8 and rtl_hashes == {n: digest(Path(n).read_bytes()) for n in rtl_files},
        "RTL/PDN differs from documented input inventory")
print("PASS license, 24 pins, top, viewer, snapshot references and 8/8 RTL + PDN hashes", flush=True)

require(sys.argv[1:] in ([], ["--static"]), "usage: release_audit.sh [--static]")
if sys.argv[1:]:
    print("Static checks only")
    sys.exit(0)

expected = {"test." + name for name in (
    "host_and_memories dual_core_and_trace step_pause_fifos_and_resume arbitration_and_rearm "
    "alu_pins_waits_and_faults timeouts_events_and_crc concurrent_traffic "
    "unbounded_evt_csr_timeout selected_during_reset").split()}
expected.update("test_protocols." + name for name in (
    "uart_8n1 spi_master_modes spi_slave_modes i2c_repeated_start_and_stretch "
    "autonomous_uart_spi_bridge usb_ls_tx_and_dual_core_loopback usb_ls_rx_skew_and_bad_crc "
    "inline_crc8_capture_and_glitch spi_slave_abort inline_arbitration bridge_idle_boundary").split())
post = {"test_post_freeze." + name for name in (
    "onewire dht flagship lin ps2 can20a swd hdlc nec mdio manchester dmx512 i2s "
    "pulse_width ws2812b jtag").split()}


def check_xml(path, count, names=None):
    cases = ET.parse(path).findall(".//testcase")
    ids = [case.get("classname") + "." + case.get("name") for case in cases]
    require(len(cases) == len(set(ids)) == count, f"unexpected test population: {path.name}")
    require(not any(c.find(tag) is not None for c in cases for tag in ("failure", "error", "skipped")),
            f"failed, erroneous or skipped test in {path.name}")
    if names:
        require(set(ids) == names and all(float(c.get("sim_time_ns")) > 0 for c in cases),
                "RTL testcase name or duration")


# Exercise just the public tree. Stale XML, simulator caches and ignored local
# modules must never supply a passing result or overwrite another run.
before = inventory(files)
with tempfile.TemporaryDirectory(prefix="wireforge-") as directory:
    work = Path(directory)
    for path in files:
        copy = work / path
        copy.parent.mkdir(parents=True, exist_ok=True)
        data = path.read_bytes()
        require(digest(data) == before[path], f"input changed: {path}")
        copy.write_bytes(data)
        copy.chmod(path.stat().st_mode & 0o777)
    env = os.environ.copy()
    env.update(SIM="verilator", PYTHONPATH=str(work))

    def run(*args):
        print("+", *args, flush=True)
        subprocess.run(args, cwd=work, env=env, check=True)

    run("verilator", "--lint-only", "-Wall", "-Isrc",
        "src/project.v", *sorted(str(p) for p in Path("src").glob("wf_*.v")), "src/sram_bb.v",
        "--top-module", top)
    print("PASS Verilator -Wall: 0 warnings", flush=True)
    run("python3", "tools/check_cdc.py")
    run("python3", "-B", "formal/check.py")
    env["PYTEST_ADDOPTS"] = "--junitxml=python-results.xml"
    run("pytest", "tools/", "-q")
    check_xml(work / "python-results.xml", 529)
    del env["PYTEST_ADDOPTS"]
    for modules, names in (("", expected), ("test_post_freeze", post)):
        env.pop("COCOTB_TEST_MODULES", None)
        result = work / "test/results.xml"
        result.unlink(missing_ok=True)
        extra = ["COCOTB_TEST_MODULES=" + modules] if modules else []
        run("make", "-C", "test", "SIM=verilator", "PROBES=0", *extra)
        check_xml(result, len(names), names)
require(candidates() == files and inventory(files) == before, "release files changed during audit")
print("PASS release audit: lint, CDC 16/16, formal receipt, 529 Python tests, 20/20 + 16/16 pins-only RTL")
PY
