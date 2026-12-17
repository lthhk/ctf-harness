"""SandboxExecutor: unified dispatch for workspace/sandbox/artifact/session tools."""
from __future__ import annotations

import base64
import binascii

import http.cookiejar
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..models.tool import ToolResult, ToolStatus
from ..net_scope import target_allowed
from . import jsfuck
from .jobs import JobManager
from ..sandbox.manager import SandboxManager
from .artifact import ArtifactStore
from .session import SessionManager
from .session import PathEscapeError as SessionPathEscape
from .jobs import PathEscapeError as JobPathEscape
from .workspace import Workspace, PathEscapeError, PatternError

#: The biggest upload the tool accepts.
MAX_UPLOAD_BYTES = 1024 * 1024
#: Raw HTTP exchanges are kept up to this size so artifact.read can still reach
#: the tail of a response that is too large for the model's per-turn preview.
MAX_HTTP_ARTIFACT_BYTES = 4 * 1024 * 1024


_STUB_PATTERNS = (
    r"其余内容省略",
    r"其余省略",
    r"其余部分省略",
    r"完整脚本见",
    r"完整内容见\s*workspace",
    r"\.\.\.\s*\[?\s*(其余|the rest|rest of)",
    r"#\s*\.\.\.\s*(省略|omitted|the rest)",
    r"pass\s*#\s*(省略|omitted)",
)


_LINEAR_LOOP_RE = re.compile(r"for\s+(\w+)\s+in\s+(range\(([^)]*)\)|string\.\w+|CHARS\b|alphabet\b)")
_BLIND_SHAPE_RE = re.compile(
    r"(?i)SUBSTRING\s*\(|ORD\s*\(|ASCII\s*\(|UNICODE\s*\(|SLEEP\s*\(|\bLIKE\b")
#: A loop over fewer values than this is not a scan of the alphabet.
_MIN_SCAN_SPAN = 30


def _range_span(expression: str) -> int:
    """How many values `range(...)` produces; 0 when it cannot be told."""
    parts = [part.strip() for part in expression.split(",") if part.strip()]
    try:
        numbers = [int(part) for part in parts]
    except ValueError:
        return 0
    if len(numbers) == 1:
        return max(0, numbers[0])
    if len(numbers) >= 2:
        return max(0, numbers[1] - numbers[0])
    return 0


def _is_candidate_loop(body: str, var: str) -> bool:
    """True when `var` is the value being tested, not the position being read.

    `for pos in range(1, 33)` walks the password's positions and is the outer
    loop of a correct binary search; `for c in range(32, 127)` walks the
    alphabet and is the scan we want to catch.
    """
    if re.search(rf"chr\(\s*{re.escape(var)}\s*\)", body):
        return True
    for match in re.finditer(rf"\b{re.escape(var)}\b", body):
        prefix = body[max(0, match.start() - 40):match.start()]
        if re.search(r"(?i)(=|==|\bLIKE\b)\s*['\"]?[^=]{0,20}$", prefix):
            return True
    return False


def _linear_scan(content: str) -> str:
    """The loop that tries every candidate value instead of halving the range.

    One position costs 62-256 requests this way and a 32-character password
    needs thousands, which no single exec can finish. The script is written
    before it runs, so saying so here saves the whole run.
    """
    if not _BLIND_SHAPE_RE.search(content or ""):
        return ""
    for match in _LINEAR_LOOP_RE.finditer(content or ""):
        var, iterable, args = match.group(1), match.group(2), match.group(3)
        if iterable.startswith("range(") and _range_span(args or "") < _MIN_SCAN_SPAN:
            continue
        body = (content or "")[match.end(): match.end() + 800]
        if _is_candidate_loop(body, var):
            return match.group(0)
    return ""


#: The length of the secrets this family of levels hands out.
_EXPECTED_SECRET_LEN = 32


def _short_position_loop(content: str, expected_len: int = _EXPECTED_SECRET_LEN) -> str:
    """The position loop of an extraction script when it covers too few positions.

    `for pos in range(1, 25)` silently produces a 24-character answer that has
    the right shape and is wrong, and nothing in the response says why. The
    expected length comes from the task, not from a constant in this file.
    """
    for match in re.finditer(r"for\s+(\w+)\s+in\s+range\(([^)]*)\)", content or ""):
        var, args = match.group(1), match.group(2)
        span = _range_span(args)
        if span <= 0 or span >= expected_len:
            continue
        # The loop variable indexes SUBSTRING somewhere in the file, usually in
        # a helper defined above the loop.
        if re.search(rf"SUBSTRING\s*\([^)]*\b{re.escape(var)}\b", content or ""):
            return str(span)
    return ""


def _payload_opening(content: str) -> str:
    """The first character of the injected value, or "" when it cannot be told.

    A quote inside the payload (closing a SQL string literal, for instance)
    says nothing about which quote opens the injection, so the whole payload
    string has to be read from its start.
    """
    match = re.search(r"(?i)payload\s*=\s*\(?\s*(f?)(['\"])", content or "")
    if not match:
        return ""
    head = (content or "")[match.end(): match.end() + 16]
    if re.match(r"\{\s*Q\s*\}|Q\b", head):
        # The quote lives in a helper variable; read it from the assignment.
        helper = re.search(r"(?m)^\s*Q\s*=\s*(['\"])(['\"])", content or "")
        return helper.group(2) if helper else ""
    if head[:1] in ('"', "'"):
        return head[0]
    # Anything else (an interpolated name, a literal username) means the
    # payload does not open by closing the target's quote.
    return "?"


#: A binary larger than this is parsed from its header and section table only;
#: scanning a gigabyte for import names is how a tool call runs out of memory.
MAX_BINARY_BYTES = 64 * 1024 * 1024

_ELF_MACHINES = {0x03: "x86", 0x3E: "x86-64", 0x28: "ARM", 0xB7: "AArch64",
                 0x08: "MIPS", 0x14: "PowerPC", 0xF3: "RISC-V"}
_ELF_TYPES = {1: "relocatable", 2: "executable", 3: "shared", 4: "core"}
_PT_GNU_STACK = 0x6474E551
_PF_X = 0x1


def _elf_info(path: Any) -> dict[str, Any]:
    """The facts a pwn/reverse step needs before it writes an exploit.

    Parsed here rather than through `objdump` so the answer does not depend on
    a tool being installed, and so the model gets structured fields instead of
    a wall of text.
    """
    import struct

    size = path.stat().st_size
    with path.open("rb") as fh:
        data = fh.read(MAX_BINARY_BYTES)
    out: dict[str, Any] = {"path": str(path.name), "bytes": size}
    if size > MAX_BINARY_BYTES:
        out["note"] = (f"文件 {size} 字节，只解析了前 {MAX_BINARY_BYTES} 字节；"
                       "导入与字符串样本可能不完整")
    if len(data) < 64 or data[:4] != b"\x7fELF":
        out["format"] = "not-an-elf"
        out["magic"] = data[:8].hex()
        return out
    bits = 64 if data[4] == 2 else 32
    endian = "little" if data[5] == 1 else "big"
    order = "<" if endian == "little" else ">"
    wide = "Q" if bits == 64 else "I"
    out.update({"format": "ELF", "bits": bits, "endian": endian})
    try:
        e_type, e_machine = struct.unpack_from(order + "HH", data, 16)
        if bits == 64:
            e_entry = struct.unpack_from(order + "Q", data, 24)[0]
            e_phoff = struct.unpack_from(order + "Q", data, 32)[0]
            e_shoff = struct.unpack_from(order + "Q", data, 40)[0]
            e_phentsize, e_phnum = struct.unpack_from(order + "HH", data, 54)
            e_shentsize, e_shnum, e_shstrndx = struct.unpack_from(order + "HHH", data, 58)
            sh_addr_off, sh_off_off, sh_size_off = 16, 24, 32
        else:
            e_entry = struct.unpack_from(order + "I", data, 24)[0]
            e_phoff = struct.unpack_from(order + "I", data, 28)[0]
            e_shoff = struct.unpack_from(order + "I", data, 32)[0]
            e_phentsize, e_phnum = struct.unpack_from(order + "HH", data, 42)
            e_shentsize, e_shnum, e_shstrndx = struct.unpack_from(order + "HHH", data, 46)
            sh_addr_off, sh_off_off, sh_size_off = 12, 16, 20
    except (struct.error, IndexError):
        out["error"] = "truncated ELF header"
        return out
    out.update({"type": _ELF_TYPES.get(e_type, f"0x{e_type:x}"),
                "arch": _ELF_MACHINES.get(e_machine, f"0x{e_machine:x}"),
                "entry": hex(e_entry)})

    # NX: the GNU_STACK program header must not be executable.
    nx: bool | None = None
    if e_phoff and e_phnum and e_phentsize:
        for i in range(e_phnum):
            base = e_phoff + i * e_phentsize
            try:
                p_type = struct.unpack_from(order + "I", data, base)[0]
                # Elf64_Phdr puts p_flags right after p_type; Elf32_Phdr puts it
                # after the size fields.
                p_flags = struct.unpack_from(order + "I", data, base + (4 if bits == 64 else 24))[0]
            except (struct.error, IndexError):
                break
            if p_type == _PT_GNU_STACK:
                nx = not bool(p_flags & _PF_X)
                break
    out["nx"] = nx

    sections: list[dict[str, Any]] = []
    names: list[str] = []
    if e_shoff and e_shnum and e_shentsize:
        try:
            str_hdr = e_shoff + e_shstrndx * e_shentsize
            str_base = struct.unpack_from(order + wide, data, str_hdr + sh_off_off)[0]
            for i in range(e_shnum):
                base = e_shoff + i * e_shentsize
                name_off = struct.unpack_from(order + "I", data, base)[0]
                addr = struct.unpack_from(order + wide, data, base + sh_addr_off)[0]
                size = struct.unpack_from(order + wide, data, base + sh_size_off)[0]
                end = data.index(b"\x00", str_base + name_off)
                name = data[str_base + name_off:end].decode("utf-8", "replace")
                names.append(name)
                if name:
                    sections.append({"name": name, "vaddr": hex(addr), "size": size})
        except (struct.error, IndexError, ValueError):
            pass
    out["sections"] = sections
    out["pie"] = out.get("type") == "shared"
    out["relro"] = "full" if ".got" in names and ".got.plt" not in names else (
        "partial" if ".got.plt" in names else None)
    out["canary"] = b"__stack_chk_fail" in data
    out["imports_sample"] = sorted({
        m.decode("utf-8", "replace") for m in
        re.findall(rb"\b([A-Za-z_][A-Za-z0-9_]{2,40})\x00", data)
        if m.startswith((b"str", b"mem", b"printf", b"read", b"write", b"gets",
                         b"system", b"exec", b"open", b"free", b"malloc", b"puts",
                         b"scanf", b"fgets", b"setvbuf", b"__stack_chk"))
    })[:60]
    out["strings_sample"] = [m.decode("utf-8", "replace") for m in
                             re.findall(rb"[\x20-\x7e]{6,60}", data)][:40]
    return out


def _abbreviated_stub(content: str) -> str:
    """The placeholder a model writes instead of copying a script it was given.

    A truncated knowledge snippet makes a 14B model "summarise" the missing
    middle with a comment, and the file then runs and does nothing.  Naming the
    placeholder is what turns a silent no-op into a fixable mistake.
    """
    for pattern in _STUB_PATTERNS:
        match = re.search(pattern, content or "")
        if match:
            return match.group(0).strip()
    return ""


def _safe_part(value: str) -> str:
    """A multipart name that cannot break the header it is written into."""
    cleaned = "".join(ch for ch in value if ch.isprintable() and ch not in '"\\\\')
    return cleaned.strip()[:120]


def _cut_url_field(data: bytes) -> str | None:
    """Report a form field whose value was cut at an unencoded "&".

    A URL field is the one form value that regularly contains "&": the query
    string of the address the server is asked to fetch.  Written raw, the
    form parser ends the value at the first "&" and the rest of the query
    arrives as separate fields - so the server fetches a different address
    than the model wrote, and the request looks like it worked.
    """
    text = data.decode("utf-8", errors="replace")
    if "://" not in text:
        return None
    for part in text.split("&"):
        if "://" in part and "?" in part:
            name = part.split("=", 1)[0]
            return (
                f"表单字段 {name} 的值里有一个没编码的 & ：表单解析会在 & 处把值切开，"
                "URL 的查询参数会被当成别的字段丢掉（服务端拿到的地址和你写的不一样，"
                "但请求照样 200，所以很难发现）。"
                "改用 web.request 的 params 传这个字段（工具会自动 percent-encode），"
                "或者自己把 & 写成 %26、= 写成 %3D。"
            )
    return None


def _malformed_json_body(data: bytes, headers: dict[str, Any]) -> str | None:
    """Report a JSON request body that cannot be parsed, if it looks like one.

    Escaping a nested query by hand is where a small model breaks: the body
    it writes is not valid JSON, the target answers with a generic parse
    error, and the model concludes the endpoint is wrong.  Saying "the body
    is not valid JSON, use the json parameter" ends that loop.
    """
    text = data.decode("utf-8", errors="replace").strip()
    if not text or text[0] not in "{[":
        return None
    content_type = ""
    for key, value in headers.items():
        if str(key).lower() == "content-type":
            content_type = str(value).lower()
            break
    if content_type and "json" not in content_type:
        return None
    try:
        json.loads(text)
    except ValueError as exc:
        return (
            f"请求体不是合法 JSON（{exc}）。不要自己手写转义："
            "用 web.request 的 json 参数传对象（例如 "
            '{"query": "query { ... }"}），工具会替你序列化并设置 Content-Type。'
        )
    return None


@dataclass
class ExecutionResult:
    result: ToolResult
    raw_stdout: bytes = b""
    raw_stderr: bytes = b""
    # Extra structured fields for tools that don't use stdout (list/read/session.open...)
    extra: dict[str, Any] | None = None


#: Runs in a subprocess with `.ocr-site` on PYTHONPATH: the OCR wheels carry
#: their own numpy/opencv, and importing them into this process would change
#: which numpy the harness itself uses.
_OCR_WORKER = r"""
import base64, json, sys
from rapidocr_onnxruntime import RapidOCR

request = json.loads(sys.stdin.read())
engine = RapidOCR()
out = {}
for name, blob in request["variants"].items():
    try:
        result, _ = engine(base64.b64decode(blob))
    except Exception as exc:  # noqa: BLE001 - one bad variant must not kill the rest
        out[name] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
        continue
    out[name] = {"items": [{"text": str(row[1]), "confidence": round(float(row[2]), 3)}
                           for row in (result or [])]}
print(json.dumps(out))
"""


def _ocr_variants(raw: bytes) -> dict[str, bytes]:
    """The same picture three ways: as-is, upscaled, and binarized.

    Captchas fail OCR for boring reasons -- too small, or a gradient that the
    engine reads as letters -- and both are fixed by preprocessing.  Returning
    all three lets the caller cross-check instead of trusting one guess.
    """
    from io import BytesIO

    from PIL import Image, ImageOps

    image = Image.open(BytesIO(raw))
    image.load()
    rgb = image.convert("RGB")

    def dump(picture: "Image.Image") -> bytes:
        buffer = BytesIO()
        picture.save(buffer, format="PNG")
        return buffer.getvalue()

    width, height = rgb.size
    gray = ImageOps.grayscale(rgb)
    histogram = gray.histogram()
    total = sum(histogram) or 1
    accumulated = 0
    threshold = 128
    for value, count in enumerate(histogram):
        accumulated += count
        if accumulated >= total / 2:
            threshold = value
            break
    return {
        "original": dump(rgb),
        "scale2x": dump(rgb.resize((max(1, width * 2), max(1, height * 2)), Image.LANCZOS)),
        "binary": dump(gray.point(lambda pixel: 255 if pixel > threshold else 0).convert("RGB")),
    }


def _ocr_site_dir() -> Path:
    import os

    return Path(os.environ.get("CTF_OCR_SITE") or (Path(__file__).resolve().parents[3] / ".ocr-site"))


def _run_ocr(variants: dict[str, bytes], charset: str = "") -> tuple[str | None, dict[str, Any], str]:
    """(backend, per-variant results, why the first backend failed)."""
    import os
    import shutil
    import subprocess
    import sys
    import tempfile

    failure = ""
    site = _ocr_site_dir()
    if site.is_dir():
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", "/tmp"),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "PYTHONPATH": str(site),
            "OMP_NUM_THREADS": "2",
        }
        request = json.dumps({"variants": {name: base64.b64encode(blob).decode("ascii")
                                          for name, blob in variants.items()}}).encode("utf-8")
        try:
            proc = subprocess.run([sys.executable, "-c", _OCR_WORKER], input=request,
                                  capture_output=True, timeout=240, env=env)
        except (subprocess.TimeoutExpired, OSError) as exc:
            failure = f"rapidocr: {exc}"
        else:
            if proc.returncode == 0:
                try:
                    return "rapidocr", json.loads(proc.stdout.decode("utf-8")), ""
                except ValueError as exc:
                    failure = f"rapidocr 输出不是 JSON：{exc}"
            else:
                failure = "rapidocr: " + proc.stderr.decode("utf-8", "replace").strip()[-300:]

    binary = shutil.which("tesseract")
    if binary:
        results: dict[str, Any] = {}
        with tempfile.TemporaryDirectory() as tmp:
            for name, blob in variants.items():
                target = Path(tmp) / f"{name}.png"
                target.write_bytes(blob)
                argv = [binary, str(target), "stdout", "--psm", "7"]
                if charset:
                    argv += ["-c", f"tessedit_char_whitelist={charset}"]
                try:
                    proc = subprocess.run(argv, capture_output=True, timeout=120)
                except (subprocess.TimeoutExpired, OSError) as exc:
                    results[name] = {"error": str(exc)[:200]}
                    continue
                if proc.returncode != 0:
                    results[name] = {"error": proc.stderr.decode("utf-8", "replace").strip()[:200]}
                    continue
                text = proc.stdout.decode("utf-8", "replace").strip()
                results[name] = {"items": [{"text": text, "confidence": 0.0}] if text else []}
        return "tesseract", results, failure
    return None, {}, failure


class SandboxExecutor:
    def __init__(
        self,
        workspace: Workspace,
        artifacts: ArtifactStore,
        sandbox: SandboxManager,
        sessions: SessionManager,
        max_output_bytes: int = 8192,
        allow_targets: list[str] | None = None,
        knowledge_manager: Any = None,
        state_store: Any = None,
        run_id: str = "",
        skill_loader: Any = None,
        max_artifact_bytes: int = MAX_HTTP_ARTIFACT_BYTES,
    ):
        self.workspace = workspace
        self.artifacts = artifacts
        self.sandbox = sandbox
        self.sessions = sessions
        self.max_output_bytes = max_output_bytes
        self.max_artifact_bytes = max(int(max_artifact_bytes), int(max_output_bytes))
        self.allow_targets = allow_targets or []
        self.knowledge_manager = knowledge_manager
        # Notes/Todo are run state, not files: they go to the RunStore (and only there).
        self.state_store = state_store
        self.run_id = run_id
        self.skill_loader = skill_loader
        self.cookies = http.cookiejar.CookieJar()
        self._counter = 0
        #: Facts the orchestrator learned from the target's own source and that
        #: a script about to be written has to agree with.
        self.target_facts: dict[str, str] = {}
        #: What the task declares about its own solution shape. A check that
        #: only makes sense for a blind extraction or a timing oracle is switched
        #: on here instead of being applied to every script.
        self.capabilities: dict[str, Any] = {}
        self._job_manager: Any = None
        self.target_profile: Any = None
        self.open_questions_provider: Any = None
        self.pin_callback: Any = None

    def set_capabilities(self, capabilities: Any) -> None:
        """Adopt the task's declared capabilities (blind extraction, timing oracle)."""
        if capabilities is None:
            self.capabilities = {}
            return
        self.capabilities = {
            "blind_extraction": bool(getattr(capabilities, "blind_extraction", False)),
            "timing_oracle": bool(getattr(capabilities, "timing_oracle", False)),
            "secret_len": getattr(capabilities, "secret_len", None),
        }

    def set_target_fact(self, key: str, value: str) -> None:
        """Record a fact read out of the target's source (e.g. its SQL quoting)."""
        if value:
            self.target_facts[key] = value

    def _tc_id(self) -> str:
        self._counter += 1
        return f"TC-{self._counter:03d}"

    def _summarize(self, data: bytes) -> tuple[str, bool]:
        text = data.decode("utf-8", errors="replace")
        truncated = len(data) > self.max_output_bytes
        if truncated:
            text = text.encode("utf-8")[:self.max_output_bytes].decode("utf-8", errors="replace")
        return text, truncated

    def execute(self, tool_name: str, arguments: dict[str, Any]) -> ExecutionResult:
        return self._annotate(self._dispatch(tool_name, arguments), tool_name)

    def _dispatch(self, tool_name: str, arguments: dict[str, Any]) -> ExecutionResult:
        tc_id = self._tc_id()
        try:
            if tool_name == "workspace.list":
                return self._ws_list(tc_id, arguments)
            if tool_name == "workspace.read":
                return self._ws_read(tc_id, arguments)
            if tool_name == "workspace.write":
                return self._ws_write(tc_id, arguments)
            if tool_name == "workspace.search":
                return self._ws_search(tc_id, arguments)
            if tool_name == "sandbox.exec":
                return self._exec(tc_id, arguments)
            if tool_name == "sandbox.probe":
                return self._sandbox_probe(tc_id)
            if tool_name == "sandbox.job_status":
                return self._job_status(tc_id, arguments)
            if tool_name == "sandbox.job_output":
                return self._job_output(tc_id, arguments)
            if tool_name == "sandbox.job_kill":
                return self._job_kill(tc_id, arguments)
            if tool_name == "notes.pin":
                return self._notes_pin(tc_id, arguments)
            if tool_name == "target.profile":
                return self._target_profile(tc_id)
            if tool_name == "binary.info":
                return self._binary_info(tc_id, arguments)
            if tool_name == "image.ocr":
                return self._image_ocr(tc_id, arguments)
            if tool_name == "payload.jsfuck":
                return self._jsfuck(tc_id, arguments)
            if tool_name == "session.open":
                return self._session_open(tc_id, arguments)
            if tool_name == "session.write":
                return self._session_write(tc_id, arguments)
            if tool_name == "session.read":
                return self._session_read(tc_id, arguments)
            if tool_name == "session.close":
                return self._session_close(tc_id, arguments)
            if tool_name == "artifact.read":
                return self._artifact_read(tc_id, arguments)
            if tool_name == "web.request":
                return self._web_request(tc_id, arguments)
            if tool_name == "web.upload":
                return self._web_upload(tc_id, arguments)
            if tool_name == "web.login":
                return self._web_login(tc_id, arguments, default_mode=False)
            if tool_name == "web.default_login":
                return self._web_login(tc_id, arguments, default_mode=True)
            if tool_name == "knowledge.lookup":
                return self._knowledge_lookup(tc_id, arguments)
            if tool_name in ("todo.list", "todo.update", "notes.list", "notes.update"):
                return self._state_tool(tc_id, tool_name, arguments)
            if tool_name in ("skill.list", "skill.read"):
                return self._skill_tool(tc_id, tool_name, arguments)
            if tool_name == "ssh.exec":
                return self._ssh_exec(tc_id, arguments)
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                summary=f"unknown tool: {tool_name}",
            ))
        except (PathEscapeError, SessionPathEscape) as exc:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.policy_denied,
                summary=str(exc),
            ))
        except FileNotFoundError as exc:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                summary=f"file not found: {exc}",
            ))
        except Exception as exc:  # noqa: BLE001 - executor must never crash the loop
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                summary=f"{type(exc).__name__}: {exc}",
            ))

    # Which data source a tool result belongs to. The model must be able to tell
    # target data from reference material and from its own generated content.
    SOURCE_KINDS = {
        "web.request": "target_response",
        "web.upload": "target_response",
        "web.login": "target_response",
        "web.default_login": "target_response",
        "knowledge.lookup": "knowledge_reference",
        "skill.list": "skill_reference",
        "skill.read": "skill_reference",
        "artifact.read": "workspace_content",
        "workspace.list": "workspace_content",
        "workspace.read": "workspace_content",
        "workspace.search": "workspace_content",
        "workspace.write": "workspace_content",
        "candidate.submit": "harness_feedback",
        "todo.update": "harness_feedback",
        "notes.update": "harness_feedback",
        "todo.list": "harness_feedback",
        "notes.list": "harness_feedback",
    }

    def _annotate(self, execution: "ExecutionResult", tool_name: str = "") -> "ExecutionResult":
        """Fill the short feedback fields; the raw output stays in the artifacts."""
        result = execution.result
        result.preview = result.summary[:600]
        result.artifact_refs = [uri for uri in (result.stdout_artifact, result.stderr_artifact) if uri]
        sizes = [int(result.metrics[key]) for key in ("stdout_bytes", "stderr_bytes") if key in result.metrics]
        result.output_size = sum(sizes) if sizes else len(result.summary.encode("utf-8"))
        if result.status == ToolStatus.ok:
            if result.exit_code not in (None, 0):
                result.error_category = "nonzero_exit"
            elif execution.extra is not None and execution.extra.get("success") is False:
                result.error_category = "execution_error"
        else:
            result.error_category = result.status.value
        result.source_kind = self.SOURCE_KINDS.get(tool_name, result.source_kind)
        result.execution_status = result.status.value
        if "http_status" in result.metrics:
            try:
                result.http_status = int(result.metrics["http_status"])
            except (TypeError, ValueError):
                result.http_status = None
        if result.stdout_artifact:
            result.response_ref = result.stdout_artifact
        return execution

    # --- workspace tools ---
    def _ws_list(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        items = self.workspace.list(args.get("path", "."))
        summary = json.dumps(items, ensure_ascii=False)
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=summary[:self.max_output_bytes],
            truncated=len(summary) > self.max_output_bytes,
            source_kind=self._workspace_source_kind(str(args.get("path", "."))),
            metrics={"items": len(items)},
        ), extra={"items": items})

    def _ws_read(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        text = self.workspace.read(args["path"], args.get("offset", 0), args.get("limit", 200))
        data = text.encode("utf-8")
        uri, _ = self.artifacts.put(data, "file_artifact", args["path"])
        summary, truncated = self._summarize(data)
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=summary, stdout_artifact=uri, truncated=truncated,
            source_kind=self._workspace_source_kind(str(args.get("path", ""))),
            metrics={"stdout_bytes": len(data)},
        ), raw_stdout=data)

    @staticmethod
    def _workspace_source_kind(path: str) -> str:
        """The staged challenge files keep their own origin."""
        return "attachment" if path.startswith("attachments/") else "workspace_content"

    def _ws_write(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        content = args["content"]
        path = str(args["path"])
        if path.endswith(".py"):
            try:
                compile(content, path, "exec")
            except SyntaxError as exc:
                bad_line = (content or "").splitlines()[exc.lineno - 1] if exc.lineno else ""
                # A file that cannot compile can only waste an exec, and the
                # model has been seen rewriting the same broken script five
                # times in a row. Refusing the write turns that loop into a
                # correction, and leaves nothing on disk for a later exec to run.
                return ExecutionResult(ToolResult(
                    tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                    exit_code=None, error_category="syntax_error",
                    summary=(
                        "拒绝写入：这份 .py **有语法错误，跑不起来**："
                        f"`{exc.msg}`（第 {exc.lineno} 行）。"
                        + (f"那一行是：{bad_line.strip()[:220]}" if bad_line else "")
                        + "\n最常见的原因：payload 里要出现双引号（用来闭合源码的引号），"
                        "而你把它写进了 `f\"...\"` 里，两个双引号撞上了；"
                        "或者你把 SQL 写在了字符串外面（`f\"{x}\" OR ...`）。"
                        "\n**改法**：先存成变量再拼——`Q = '\"'`（或 `Q = chr(34)`），然后整条 payload "
                        "写在一个字符串里：`payload = f\"{Q} OR (SELECT SLEEP({SLEEP}) FROM users "
                        "WHERE username='{TARGET_USER}' AND {condition}) -- -\"`。"
                        "\n改好再写一次；不要原样重发同一份内容。"
                        "\n⚠️ 如果你已经**连续几次**写出同一份坏脚本：问题通常是把很多层嵌套"
                        "（`Request(URL, headers={...}, data=urlencode({...}))`）塞进了一行，"
                        "写着写着引号就配不上。**别自己拼请求**——照抄知识库那份脚本，"
                        "它把请求拆成了三行：先 `sql = f\"...\"`，再 "
                        "`req = urllib.request.Request(URL, data=urllib.parse.urlencode({\"username\": sql}).encode())`，"
                        "最后 `req.add_header(\"Authorization\", AUTH)`。"
                    ),
                ), extra={"path": path})
        blind = bool(self.capabilities.get("blind_extraction"))
        timing = bool(self.capabilities.get("timing_oracle"))
        secret_len = self.capabilities.get("secret_len")
        if blind and _BLIND_SHAPE_RE.search(content or ""):
            # A blind-injection script that never loops over the password's
            # positions cannot extract anything; the model has been seen
            # writing one that just prints its own payload as "PASSWORD".
            if not re.search(r"(?:for|while)\b[\s\S]{0,600}?SUBSTRING\s*\(", content or ""):
                return ExecutionResult(ToolResult(
                    tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                    exit_code=None, error_category="not_an_extraction_script",
                    summary=(
                        "拒绝写入：这份脚本**没有逐位取字符的循环**——盲注要一位一位地试，"
                        "没有 `for`/`while` 包住 `SUBSTRING(password,pos,1)` 就什么都取不出来。"
                        "知识库里那份脚本的结构是："
                        "`def char_at(pos)` 里 `while low < high:` 二分 "
                        "`ORD(SUBSTRING(password,{pos},1)) > {mid}`，"
                        "外层 `\"\".join(char_at(pos) for pos in range(1, 33))`。"
                        "请**原样照抄**那份脚本（只改 URL / USER / PASS / TARGET_USER / "
                        "SLEEP / THRESHOLD），不要自己简化成一两条请求。"
                    ),
                ), extra={"path": path})
            short_loop = _short_position_loop(content, int(secret_len)) if secret_len else ""
            if short_loop:
                return ExecutionResult(ToolResult(
                    tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                    exit_code=None, error_category="too_few_positions",
                    summary=(
                        "拒绝写入：脚本的取位循环只覆盖 "
                        + short_loop
                        + " 位（`range(...)`）——这一类关卡的口令是 **32 位**，"
                        "只取 24 位交上去必然被拒，而且从响应里看不出来是短了。"
                        "**改法**：先探长度再按长度取，或者直接按 32 位取——"
                        "把循环写成 `for pos in range(1, 33)`（或先 "
                        "`LENGTH(password) > n` 二分出长度 L，再 `range(1, L + 1)`）。"
                    ),
                ), extra={"path": path})
            printed = re.search(r"(?i)print\s*\([^\n]{0,200}?PASSWORD[^\n]{0,200}\)", content or "")
            if printed and re.search(r"(?i)payload|SLEEP|\bOR\s*\(", printed.group(0)):
                return ExecutionResult(ToolResult(
                    tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                    exit_code=None, error_category="prints_the_payload",
                    summary=(
                        "拒绝写入：脚本 `print` 出来的是**payload 本身**（含 `SLEEP` / `OR (`），"
                        "不是口令。答案必须是从目标响应里**逐位取出来**的那一串，"
                        "打印自己构造的字符串永远不可能对。"
                        "把 `print` 的内容改成二分循环拼出来的 `password` 变量，"
                        "并照抄知识库那份完整脚本。"
                    ),
                ), extra={"path": path})
        rel = self.workspace.write(path, content)
        summary = f"written: {rel} ({len(content)} chars)"
        if _BLIND_SHAPE_RE.search(content or ""):
            if re.search(r"(?i)\bLIKE\b", content) and not re.search(
                    r"(?i)ORD\s*\(\s*SUBSTRING|ASCII\s*\(\s*SUBSTRING|UNICODE\s*\(\s*SUBSTRING",
                    content):
                summary += (
                    "\n[write_hint] 脚本用 `LIKE` 拼前缀来试字符——那是**逐字符扫描**"
                    "（一位 95 次请求，32 位就是三千次，跑不完），而且拼错时整条语句就是坏的。"
                    "改成**按位二分**：条件位置直接写 "
                    "`ORD(SUBSTRING(password,pos,1)) > mid`，"
                    "每次把区间减半，一位只要 ~6 次；`mid` 在 32..126 之间取。"
                )
            seen_quote = self.target_facts.get("sql_quote", "")
            payload_quote = _payload_opening(content)
            if seen_quote and payload_quote == "?":
                summary += (
                    "\n[write_hint] payload 是以**用户名**开头的（`f\"{target_user}...\"`），"
                    "没有用来闭合源码引号的字符——注入根本没发生，语句只是把整段当成一个字符串比较，"
                    f"**永远不会睡**。源码里字段是 {seen_quote} 号包住的，"
                    f"payload 必须以 {seen_quote} 开头：`{seen_quote} OR (SELECT SLEEP(2) FROM users "
                    "WHERE username='<下一关账号>' AND ORD(SUBSTRING(password,pos,1))>mid) -- -`。"
                    "建议先 `Q = '" + seen_quote + "'` 存成变量，再 `payload = f\"{Q} OR ...\"`。"
                )
            elif seen_quote and payload_quote and payload_quote != "?" and payload_quote != seen_quote:
                summary += (
                    "\n[write_hint] payload 用的引号和目标源码**不一致**："
                    f"源码里字段是 {seen_quote} 号包住的（`where ...={seen_quote}...{seen_quote}`），"
                    f"而你的 payload 用的是 {payload_quote} 号——"
                    "这样引号闭合不上，整条语句变成一个普通字符串比较，**永远不会睡**。"
                    f"把 payload 开头改成 {seen_quote}："
                    f"`{seen_quote} OR (SELECT SLEEP(2) FROM users WHERE username='<下一关账号>' "
                    f"AND ORD(SUBSTRING(password,pos,1))>mid) -- -`"
                )
            threshold = re.search(r"(?i)threshold\s*=\s*([0-9.]+)", content)
            if threshold and float(threshold.group(1)) < 1.0 and timing:
                return ExecutionResult(ToolResult(
                    tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                    exit_code=None, error_category="threshold_below_baseline",
                    summary=(
                        "拒绝写入：`threshold = " + threshold.group(1) + "` **比基线还小**："
                        "一次普通请求就要 1 秒出头，所以**每个**请求都会被判成「真」，"
                        "脚本会在第一个探测就返回，长度/字符全错。"
                        "先量基线（一次不带 SLEEP 的请求；本环境实测约 1.1s，别的目标要自己量），"
                        "阈值取「基线」与「基线+SLEEP」之间——SLEEP=2 时用 **2.0**。"
                    ),
                ), extra={"path": path})
            if threshold and float(threshold.group(1)) < 1.0:
                summary += (
                    "\n[write_hint] `threshold = " + threshold.group(1) + "` **比基线还小**："
                    "一次普通请求就要 1 秒出头，所以**每个**请求都会被判成「真」，"
                    "脚本会在第一个探测就返回，长度/字符全错。"
                    "先量基线（一次不带 SLEEP 的请求；本环境实测约 1.1s，别的目标要自己量），"
                    "阈值取「基线」与「基线+SLEEP」之间——SLEEP=2 时用 **2.0**。"
                )
            # The call usually nests another call, so the argument list is not
            # a simple bracket-free span.
            small_timeout = re.search(r"urlopen\([^\n]{0,200}?timeout\s*=\s*([0-9.]+)", content)
            if small_timeout and float(small_timeout.group(1)) < 10 and timing:
                return ExecutionResult(ToolResult(
                    tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                    exit_code=None, error_category="timeout_below_sleep",
                    summary=(
                        "拒绝写入：`urlopen(..., timeout=" + small_timeout.group(1) + ")` **太小了**："
                        "时间型盲注里，条件为真时数据库要睡 SLEEP 秒，响应时间 ≈ 基线 + SLEEP（约 3 秒）。"
                        "timeout 比它小，真条件就会抛超时，而 except 分支把它当成失败——"
                        "于是 probe **永远返回 False**，二分必然收敛到错误字符。"
                        "把 timeout 调到 **30~60** 秒。"
                    ),
                ), extra={"path": path})
            if small_timeout and float(small_timeout.group(1)) < 10:
                summary += (
                    "\n[write_hint] `urlopen(..., timeout=" + small_timeout.group(1) + ")` "
                    "**太小了**：时间型盲注里，条件为真时数据库要睡 SLEEP 秒，"
                    "响应时间 ≈ 基线 + SLEEP（约 3 秒）。timeout 比它小，真条件就会抛超时，"
                    "而 except 分支把它当成失败——于是 probe **永远返回 False**，"
                    "二分必然收敛到错误字符。把 timeout 调到 **30~60** 秒。"
                )
            if (re.search(r"(?i)SLEEP\s*\(", content)
                    and re.search(r"(?i)SUBSTRING\s*\(", content)
                    # ORD(SUBSTRING(password,{pos},1)) = {low}: the equality check
                    # sits one bracket outside SUBSTRING, so allow the extra ")".
                    and not re.search(
                        r"(?i)SUBSTRING\s*\([^)]{0,80}\)\s*\)?\s*=\s*\{?\s*(low|lo|mid|c|code|best)\b",
                        content)):
                summary += (
                    "\n[write_hint] 这份时间盲注脚本**只做二分、没有等值校验**——"
                    "实测约 1~2% 的探测会被网络抖动翻转（本环境），二分只要错一次结果就偏几码，"
                    "N 位里错一位整串就废了（实测「只二分」取出的 32 位串被下一关 401 拒绝）。"
                    "在 `char_at` 的二分循环**之后**加一次等值确认，失败就整位重做："
                    "`if probe(f\"ORD(SUBSTRING(password,{pos},1)) = {low}\", votes=3): return chr(low)`，"
                    "并把外层包成 `for _ in range(3):` 重试。"
                )
            if re.search(r"(?i)except[^\n]{0,40}:\s*\n?\s*return\s+False", content) and re.search(
                    r"(?i)SLEEP\s*\(", content):
                summary += (
                    "\n[write_hint] 脚本在 `except` 里直接 `return False`——"
                    "时间型盲注的真条件**正是靠响应变慢**判定的，"
                    "一旦超时/异常被当成假，probe 就永远为假。"
                    "把 timeout 调大（30~60 秒），并让 except 分支**打印异常**而不是直接返回 False。"
                )
        scan = _linear_scan(content)
        if scan:
            summary += (
                "\n[write_hint] 脚本在**逐个候选值试**（`" + scan + "`）——"
                "一位要 62~256 次请求，32 位就是几千次，一次 sandbox.exec 跑不完。"
                "改成**按位二分**：比较码值 `ORD(SUBSTRING(password,pos,1)) > mid`，"
                "每次把区间减半，一位只要 ~6 次；"
                "或者直接**原样照抄**知识库里那份现成脚本（它已经写好二分），"
                "只改 URL / USER / PASS / TARGET(_USER) 这几个占位值。"
            )
        stub = _abbreviated_stub(content)
        if stub:
            summary += (
                "\n[write_hint] 这份文件里有一处**省略占位**（"
                + stub + "）——被省略掉的代码不会存在，脚本跑到那里就是 NameError "
                "或者什么都不做。知识库里的脚本是**完整可跑**的："
                "把它原样抄下来，只改 URL / USER / PASS / TARGET 这几个占位值，"
                "**不要用注释把中间一段省掉**。若你确实只想先跑一部分，"
                "就把那部分单独写成一个完整的小脚本（函数 + 调用 + print）。"
            )
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=summary,
        ), extra={"path": rel})

    def _ws_search(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        try:
            matches = self.workspace.search(args["pattern"], args.get("path", "."),
                                           args.get("regex", False))
        except PatternError as exc:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                summary=f"workspace.search 参数不合法：{exc}"))
        except PathEscapeError as exc:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.policy_denied,
                summary=f"workspace.search 路径越界：{exc}"))
        text = "\n".join(matches)
        data = text.encode("utf-8")
        uri, _ = self.artifacts.put(data, "tool_output", "workspace.search")
        summary, truncated = self._summarize(data)
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=summary or "(no matches)", stdout_artifact=uri, truncated=truncated,
            metrics={"matches": len(matches)},
        ), raw_stdout=data)

    # ---------- environment probe ----------
    #: What a solver usually reaches for. A missing entry is reported as null so
    #: the model can tell "not installed" from "not probed".
    _PROBE_BINARIES = (
        "python3", "pip3", "gcc", "g++", "make", "gdb", "objdump", "readelf", "nm",
        "strings", "file", "xxd", "od", "base64", "openssl", "perl", "node", "nc",
        "socat", "curl", "wget", "tcpdump", "git", "jq", "awk", "sed", "grep", "find",
        "zip", "unzip", "tar", "7z", "php", "ruby", "nmap", "sqlmap", "john", "hashcat",
        "tshark", "binwalk", "foremost", "steghide", "exiftool", "tesseract",
    )
    _PROBE_MODULES = (
        "requests", "pwn", "angr", "z3", "sympy", "Crypto", "nacl", "bs4", "lxml",
        "yaml", "jsonschema", "numpy", "PIL", "scapy", "impacket", "paramiko",
        "elftools", "capstone", "keystone", "unicorn",
    )

    def _sandbox_probe(self, tc_id: str) -> ExecutionResult:
        """What this sandbox can actually run, instead of a hardcoded list."""
        import importlib.util
        import shutil
        import socket
        import sys

        executables = {name: (shutil.which(name) or None) for name in self._PROBE_BINARIES}
        modules: dict[str, str | None] = {}
        for name in self._PROBE_MODULES:
            try:
                spec = importlib.util.find_spec(name)
            except (ImportError, ValueError):
                spec = None
            modules[name] = "installed" if spec is not None else None
        addresses: list[str] = []
        try:
            # The address the kernel would pick to leave this machine: the one
            # the target sees as our source IP.  A challenge that asks us to be
            # called back -- an SSRF callback, a reverse shell -- needs it, and
            # guessing `example.com` is what a run did instead.
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.connect(("10.255.255.255", 1))
            addresses.append(probe.getsockname()[0])
            probe.close()
        except OSError:
            pass
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                address = str(info[4][0])
                if address not in addresses and not address.startswith("127."):
                    addresses.append(address)
        except OSError:
            pass
        payload = {
            "python": sys.version.split()[0],
            "cwd": str(self.workspace.root),
            "addresses": addresses,
            "addresses_note": "本机出口地址；需要目标主动回调我们（SSRF 回调、反弹 shell）时用这里的地址",
            "executables": executables,
            "modules": modules,
        }
        data = json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8")
        summary, truncated = self._summarize(data)
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=summary, truncated=truncated,
            metrics={"stdout_bytes": len(data)},
        ), raw_stdout=data)

    # ---------- background jobs ----------
    def _jobs(self) -> JobManager:
        if self._job_manager is None:
            runtime = getattr(self.sandbox, "runtime", None)
            self._job_manager = JobManager(
                self.workspace.root,
                secret_names=list(getattr(runtime, "secret_names", []) or []))
        return self._job_manager

    def _job_status(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        job = self._jobs().get(str(args["job_id"]))
        if job is None:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                summary=f"unknown job_id: {args['job_id']}"))
        payload = {"job_id": job.job_id, "state": job.state(), "exit_code": job.exit_code,
                   "bytes_out": job.bytes_out(), "elapsed_s": job.elapsed_s()}
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=data.decode("utf-8"), metrics={"stdout_bytes": len(data)},
        ), raw_stdout=data)

    def _job_output(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        offset = int(args.get("offset", 0) or 0)
        limit = int(args.get("limit", 8192) or 8192)
        job_id = str(args["job_id"])
        data, next_offset = self._jobs().read_output(job_id, offset, limit)
        summary, truncated = self._summarize(data)
        # The chunk is an artifact of its own: a value that only ever appears in
        # a background job's output is still something the run produced, and the
        # harness must be able to see it (a candidate read from here was refused
        # once as "made up" and the run died on it).
        stdout_uri = ""
        if data:
            stdout_uri, _ = self.artifacts.put(data, "tool_output", f"job {job_id} @{offset}")
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=f"{summary}\n[next_offset={next_offset}]", truncated=truncated,
            stdout_artifact=stdout_uri,
            metrics={"stdout_bytes": len(data), "next_offset": next_offset},
        ), raw_stdout=data)

    def _job_kill(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        killed = self._jobs().kill(str(args["job_id"]))
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary="killed" if killed else "already finished or unknown",
        ), extra={"killed": killed})

    # ---------- evidence pin ----------
    def _notes_pin(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        ref = str(args.get("artifact_ref") or "")
        if ref and not re.match(r"^artifact://sha256/[0-9a-f]{64}$", ref):
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                summary="artifact_ref 必须是 artifact://sha256/<64 位十六进制>"))
        line_range = args.get("line_range")
        if line_range is not None:
            line_range = (int(line_range[0]), int(line_range[1]))
        if self.pin_callback is None:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                summary="notes.pin unavailable: this run has no pin channel"))
        self.pin_callback(text=str(args.get("note") or ""), artifact_ref=ref,
                          line_range=line_range, evidence_refs=[ref] if ref else [])
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=f"pinned: {ref or args.get('note')}",
        ), extra={"pinned": True})

    # ---------- target profile ----------
    def _target_profile(self, tc_id: str) -> ExecutionResult:
        profile = self.target_profile
        if profile is None:
            payload: dict[str, Any] = {"error": "this run has no target profile"}
        else:
            payload = profile.render(self.open_questions_provider() if self.open_questions_provider else [])
        data = json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8")
        summary, truncated = self._summarize(data)
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=summary, truncated=truncated, metrics={"stdout_bytes": len(data)},
        ), raw_stdout=data)

    # ---------- binary inspection ----------
    def _binary_info(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        try:
            target = self.workspace.resolve(str(args["path"]))
        except Exception:  # noqa: BLE001 - a bad path is an argument error
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                summary=f"path escapes workspace: {args['path']!r}"))
        if not target.is_file():
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                summary=f"not a file: {args['path']}"))
        payload = _elf_info(target)
        data = json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8")
        summary, truncated = self._summarize(data)
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=summary, truncated=truncated, metrics={"stdout_bytes": len(data)},
        ), raw_stdout=data)

    def _image_ocr(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        """Read the text out of an image -- captchas, images-as-data, stego-lite."""
        path_arg = args.get("path")
        b64_arg = args.get("data_base64")
        if bool(path_arg) == bool(b64_arg):
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                error_category="invalid_arguments",
                summary="path 与 data_base64 二选一：给 workspace 里的文件路径，"
                        "或者直接给图片的 base64（页面内嵌的验证码不用先落盘）。"))

        if path_arg:
            try:
                target = self.workspace.resolve(str(path_arg))
            except Exception:  # noqa: BLE001 - a bad path is an argument error
                return ExecutionResult(ToolResult(
                    tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                    error_category="invalid_arguments",
                    summary=f"path escapes workspace: {path_arg!r}"))
            if not target.is_file():
                return ExecutionResult(ToolResult(
                    tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                    error_category="invalid_arguments",
                    summary=f"not a file: {path_arg}"))
            raw = target.read_bytes()
        else:
            text = str(b64_arg).strip()
            if text.startswith("data:"):
                text = text.split(",", 1)[1] if "," in text else ""
            try:
                raw = base64.b64decode(text, validate=False)
            except (binascii.Error, ValueError) as exc:
                return ExecutionResult(ToolResult(
                    tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                    error_category="invalid_arguments",
                    summary=f"data_base64 不是合法 base64：{exc}"))
        if not raw:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                error_category="invalid_arguments",
                summary="图片内容为空"))

        try:
            variants = _ocr_variants(raw)
        except ImportError as exc:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                error_category="execution_error",
                summary=f"本机 Python 没有 Pillow，image.ocr 不可用：{exc}"))
        except Exception as exc:  # noqa: BLE001 - not an image, most likely
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                error_category="invalid_arguments",
                summary=f"读不出图片（不是 PNG/JPEG？）：{type(exc).__name__}: {exc}"[:300]))

        backend, per_variant, failure = _run_ocr(variants, str(args.get("charset") or ""))
        if backend is None:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                error_category="execution_error",
                summary=(
                    "本机没有可用的 OCR 后端（需要 `.ocr-site` 里的 rapidocr，或 `tesseract`）。"
                    "先别硬啃：**很多验证码题考的是逻辑缺陷**（同一个验证码能重放、答案就放在 "
                    "cookie/响应里、服务端根本不校验），先确认这一点。"
                    "确实要识别时，用 `sandbox.exec` 跑模板匹配脚本（见知识库 captcha-ocr）。"
                    + (f"\n后端报错：{failure}" if failure else ""))))

        candidates: list[dict[str, Any]] = []
        for name, entry in per_variant.items():
            if entry.get("error"):
                candidates.append({"variant": name, "error": entry["error"]})
                continue
            items = entry.get("items") or []
            text = "".join(str(item.get("text", "")) for item in items)
            scores = [float(item.get("confidence", 0.0)) for item in items]
            candidates.append({
                "variant": name,
                "text": text,
                "confidence": round(sum(scores) / len(scores), 3) if scores else 0.0,
                "lines": [str(item.get("text", "")) for item in items],
            })

        usable = [c for c in candidates if c.get("text")]
        best = max(usable, key=lambda c: c["confidence"], default=None)
        charset = str(args.get("charset") or "")
        payload: dict[str, Any] = {
            "backend": backend,
            "text": best["text"] if best else "",
            "confidence": best["confidence"] if best else 0.0,
            "candidates": candidates,
        }
        if charset:
            allowed = set(charset)
            payload["charset"] = charset
            payload["text_in_charset"] = "".join(c for c in payload["text"] if c in allowed)
            payload["dropped"] = "".join(sorted({c for c in payload["text"] if c not in allowed}))
        payload["note"] = (
            "多变体结果不一致时别急着采信：`text_in_charset` 去掉的是 OCR 认错的字符，"
            "常见的是 0/O、1/l、5/S。先看目标是否真校验验证码（重放一次旧验证码试试），"
            "再决定用哪个结果；都不像就把图片放大后重试。"
        )
        data = json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8")
        summary, truncated = self._summarize(data)
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=summary, truncated=truncated, metrics={"stdout_bytes": len(data)},
        ), raw_stdout=data)

    def _jsfuck(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        """Encode JS as `[]()!+` only, and leave the payload in the workspace."""
        code = str(args.get("code") or "")
        if not code.strip():
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                error_category="invalid_arguments",
                summary="code 不能为空：要执行的那句 JS，例如 `alert(1)`"))
        if len(code) > 500:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                error_category="invalid_arguments",
                summary=(
                    f"code 有 {len(code)} 字符，太长了：JSFuck 按字符放大（未映射字符一个约 2000 字符），"
                    "这段会生成几兆的载荷，既发不出去也会把上下文撑爆。"
                    "只写**一句**要执行的 JS（`alert(1)`、`fetch('/api/x',{method:'POST'})`），"
                    "要更长的逻辑就分步做或换成非 JSFuck 的打法。")))
        try:
            payload = jsfuck.encode(code, execute=bool(args.get("execute", True)))
        except ValueError as exc:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                error_category="invalid_arguments",
                summary=f"编码失败：{exc}"))
        problems = jsfuck.validate(payload)
        rel = str(args.get("path") or "jsfuck_payload.txt")
        try:
            written = self.workspace.write(rel, payload)
        except PatternError as exc:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                error_category="invalid_arguments", summary=str(exc)))
        result = {
            "path": str(written),
            "length": len(payload),
            "charset_ok": not problems,
            "problems": problems,
            "preview": payload[:80],
            "note": (
                "载荷**已经写进 workspace**，只含 `[]()!+`。不要把它抄进上下文、也不要手写改写——"
                "用 `sandbox.exec` 跑脚本读这个文件再发送（作为 POST body 或 URL 参数；"
                "需要 URL 编码时编码的是文件内容）。"
                "先确认注入点真的执行 JS：这类过滤器通常放行标点但禁掉字母数字和尖括号，"
                "注入点必须落在已有的 <script> 或事件属性里。"
            ),
        }
        data = json.dumps(result, ensure_ascii=False, indent=1).encode("utf-8")
        summary, truncated = self._summarize(data)
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=summary, truncated=truncated, metrics={"stdout_bytes": len(data)},
        ), raw_stdout=data)

    def _script_source(self, argv: list[str], cwd: str) -> str:
        """Source of the script this exec ran, or "" when it cannot be read.

        A diagnostic about a script is only useful when it can see the script;
        the model wrote it a moment ago, so reading it back costs nothing.
        """
        for arg in argv:
            if not isinstance(arg, str) or not arg.endswith(".py"):
                continue
            rel = arg if cwd in (".", "", None) else f"{cwd.rstrip('/')}/{arg}"
            try:
                return self.workspace.read(rel, 0, 400)
            except Exception:  # noqa: BLE001 - a hint is best effort
                return ""
        return ""

    def _exec(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        if args.get("background"):
            try:
                job = self._jobs().spawn(list(args["argv"]), str(args.get("cwd", ".")),
                                         int(args.get("max_lifetime_seconds", 3600)))
            except JobPathEscape as exc:
                return ExecutionResult(ToolResult(
                    tool_call_id=tc_id, status=ToolStatus.policy_denied,
                    summary=f"cwd escapes workspace: {args.get('cwd', '.')!r}"), raw_stdout=b"")
            # The work outlives the turn: a script that talks to the target for
            # twenty minutes cannot fit in a synchronous exec, and killing it at
            # the cap throws away everything it had already extracted.
            payload = {"job_id": job.job_id, "state": job.state(),
                       "stdout": str(job.stdout_path.name)}
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
                summary=data.decode("utf-8")
                + "\n[job_hint] 任务在**后台**跑，不会自动结束也不会自动把结果交给你。"
                "下一步必须轮询：`sandbox.job_status(job_id)` 看状态与已产出字节数，"
                "`sandbox.job_output(job_id, offset=<上次返回的 next_offset>)` 续读输出，"
                "不要把 job_id 丢下不管去做别的事；确认 state=done/failed 之后再判断结果。"
                "**注意轮询的成本**：每次轮询都是一次完整的模型请求（要重发整个上下文）。"
                "所以脚本要**边跑边打印**（每步一行），否则轮询拿不到新信息、只是在烧预算；"
                "如果这个任务本来就一口气跑到底，用**同步** `sandbox.exec`"
                "（`timeout_seconds` 最大 900）更省一次请求。",
                metrics={"stdout_bytes": len(data)},
            ), raw_stdout=data, extra={"job_id": job.job_id})
        outcome = self.sandbox.execute(
            argv=list(args["argv"]), cwd=args.get("cwd", "."),
            timeout=int(args.get("timeout_seconds", 30)),
            stdin=args.get("stdin_text"),
        )
        stdout_uri, _ = self.artifacts.put(outcome.stdout, "tool_output", "stdout")
        stderr_uri, _ = self.artifacts.put(outcome.stderr, "tool_output", "stderr")
        summary, truncated = self._summarize(outcome.stdout)
        if outcome.stderr:
            err, _ = self._summarize(outcome.stderr)
            summary = f"{summary}\n[stderr]\n{err}"
        if outcome.error:
            summary = f"{summary}\n[harness] {outcome.error}"
        printed = outcome.stdout.decode("utf-8", errors="replace")
        err_all = printed + outcome.stderr.decode("utf-8", errors="replace")
        name_error = re.search(r"NameError: name '([^']+)' is not defined", err_all)
        if name_error:
            summary = summary + (
                f"\n[exec_hint] 脚本报 `NameError: name '{name_error.group(1)}' is not defined`——"
                f"`{name_error.group(1)}` 既没定义也没 import。常见原因："
                "① 用了 `urllib.error` 但只 `import urllib.request`（要写 `import urllib.error`）；"
                "② 用 `urllib.parse.urlencode` 但没 import；"
                "③ 复制脚本时把中间的函数定义**省略掉了**（函数没了，调用它的名字自然不存在）。"
                "先用 workspace.read 把文件读一遍，确认该有的 import 和函数定义都在，再改再跑。"
            )
        if "a bytes-like object is required" in err_all:
            summary = summary + (
                "\n[exec_hint] 报错是 `a bytes-like object is required, not 'str'`："
                "传给 base64/bytes 类函数的是 str。改成 "
                "`base64.b64encode(f\"{USER}:{PASS}\".encode()).decode()`——"
                "**别漏 `.encode()`**（encode 之后是 bytes，decode 回 str 才是头里要的值）。"
            )
        if "timeout" in (outcome.error or "").lower() or "timeout" in printed.lower():
            summary = summary + (
                "\n[exec_hint] 脚本**超时**了——它没跑完就被杀掉了。"
                "这类脚本要发几百次请求，几十秒起步："
                "`sandbox.exec` 的 `timeout_seconds` 上限是 **900**（不是 300），先把它调满；"
                "还不够就用 **`background=true`** 把任务放到后台（立即返回 job_id），"
                "然后 `sandbox.job_status` 查状态、`sandbox.job_output` 从 offset 续读输出。"
                "**后台任务不会自己把结果交给你——必须轮询它。**"
            )
        err_text = outcome.stderr.decode("utf-8", errors="replace")
        auth_match = re.search(
            r"(?i)(?:HTTP Error\s+|HTTP/\d(?:\.\d)?\s+)(401|403)\b"
            r"|(?:^|\n)\s*(401|403)\s+(?:Unauthorized|Forbidden)\b",
            printed + "\n" + err_text,
        )
        if auth_match:
            code = next(group for group in auth_match.groups() if group)
            meaning = (
                "401 表示请求没有带上目标认可的身份，或凭据未通过认证；"
                "它不一定是 HTTP Basic。"
                if code == "401"
                else "403 表示请求可能已有身份，但被角色/scope、对象归属、来源、"
                "代理或上游策略拒绝；它不一定只能靠 SSRF。"
            )
            summary = summary + (
                f"\n[exec_hint] 输出里出现了 HTTP {code}。{meaning}"
                "如果这只是脚本打印的 `HTTP Error` 文本，说明上游响应头和正文已经丢失："
                "先在代码里捕获 HTTPError，打印状态码、响应头和正文前 500 字节；"
                "再按响应确认认证方案（Basic/Bearer/JWT/Cookie/表单登录）、"
                "token 是否过期或受众/角色/scope 不符、代理是否透传请求头。"
                "如果响应明确要求 Basic，就用 basic_auth 参数；否则不要猜 Basic。"
                "同一端点连续得到相同 401/403 时停止盲试弱密钥或载荷变体。"
            )
        if (not outcome.error and outcome.exit_code == 0 and printed.strip()
                and re.search(r"[:=]\s*$", printed.strip().splitlines()[-1])):
            summary = summary + (
                "\n[exec_hint] 脚本最后一行打印出来是**空值**——"
                "不要把这个空值当结果。先在 `except` 分支打印异常类型、HTTP 状态码、"
                "关键响应头和响应正文前 200 字节，确认请求是否到达目标、参数位置和认证头是否正确；"
                "若是 401/403，按响应指明的方案检查凭据与权限，不要盲目改载荷或猜 Basic。"
            )
        if (not outcome.error and outcome.exit_code == 0
                and not outcome.stdout.strip() and not outcome.stderr.strip()):
            summary = summary + (
                "\n[exec_hint] 脚本跑完了，但**一个字都没输出**——"
                "多半是脚本没写完：只定义了函数、没有调用它的代码"
                "（末尾缺主循环/调用），或者忘了 print。"
                "先用 workspace.read 把脚本读一遍，确认最后几行真的执行了。"
            )
        script = self._script_source(list(args["argv"]), str(args.get("cwd", ".")))
        if script:
            timing = re.search(r"time\.(time|monotonic|perf_counter)\s*\(", script)
            sql_shaped = re.search(r"(?i)SUBSTRING\s*\(|ORD\s*\(|ASCII\s*\(|UNICODE\s*\(", script)
            # A timing probe that injects a delay is a blind-injection script even
            # when the comparison itself is written differently.
            sqlish = sql_shaped or re.search(r"(?i)SLEEP\s*\(|pg_sleep|SELECT\s+.*\s+FROM\s", script)
            no_delay = not re.search(r"(?i)SLEEP\s*\(|pg_sleep|DBMS_LOCK|WAITFOR", script)
            if (timing and no_delay and not sql_shaped
                    and re.search(r"(?i)urlopen|requests\.|httpx|http\.client", script)):
                summary = summary + (
                    "\n[exec_hint] 脚本在用**耗时**判真假（用了 time.time()/monotonic），"
                    "但没有任何延迟探针（例如 `SLEEP`）。如果目标本身没有条件性延迟，"
                    "真假两种情况的响应耗时完全相同，二分只会收敛到错误字符；"
                    "先测一次基线，确认耗时差确实由条件造成，再决定判据与阈值。"
                )
            if timing and sql_shaped and no_delay:
                summary = summary + (
                    "\n[exec_hint] 脚本在**按耗时判真假**（用了 time.time()/monotonic），"
                    "但 payload 里**没有任何 `SLEEP(...)`**——"
                    "如果目标的源码里本身没有 sleep()，真假两种情况的耗时完全一样，"
                    "二分只会收敛到错误字符，跑完就是空口令。"
                    "时间型盲注必须**自己注入延迟**，例如："
                    "`\" OR (SELECT SLEEP(2) FROM users WHERE username='<下一关账号>' "
                    "AND ORD(SUBSTRING(password,1,1))>77) -- -`；"
                    "先发一次不带 SLEEP 的请求量基线（通常 1 秒出头），"
                    "阈值取「基线」与「基线+SLEEP」之间。"
                )
            if timing and sqlish and re.search(r"ThreadPoolExecutor|multiprocessing|threading\.Thread", script):
                summary = summary + (
                    "\n[exec_hint] 这份脚本**并发**跑了时间型盲注——并发的 `SLEEP` 会互相把响应时间"
                    "拖长，假条件也会被拖过阈值，取出来的串就会是乱码（本环境实测 1 路干净、2 路开始错位、"
                    "8 路整串乱码）。**改成单线程顺序跑**（去掉 ThreadPoolExecutor，"
                    "用 `\"\".join(char_at(pos) for pos in range(1, 33))`），"
                    "并把 `timeout_seconds` 调到 900（单线程 32 位约 8 分钟）。"
                )
            printed_pw = re.search(r"(?i)PASSWORD\s*[:=]\s*(\S+)", printed)
            if timing and sqlish and printed_pw and re.search(r"[^A-Za-z0-9]", printed_pw.group(1)):
                summary = summary + (
                    "\n[exec_hint] 取出来的串里有**非字母数字字符**（"
                    + printed_pw.group(1)[:40]
                    + "）——时间盲注的二分收敛错了，不是口令本身长这样。"
                    "先确认：① 脚本是**单线程**（并发会污染耗时）；② 阈值在「基线」与「基线+SLEEP」之间；"
                    "③ payload 里确实有 `SLEEP(...)`。改完重跑，别把这串当答案提交。"
                )
            boolean_oracle = re.search(r"(?i)TRUE_WORD|in\s+html|in\s+content|in\s+resp", script)
            if boolean_oracle and not timing and re.search(r"(?i)PASSWORD\s*[:=]", printed):
                summary = summary + (
                    "\n[exec_hint] 脚本用的是**布尔判据**（在响应正文里找一个词）。"
                    "先确认目标的源码里那两行 `echo`（存在/不存在）**没有被 `//` 注释掉**："
                    "若被注释掉，响应正文永远不变，这个判据永远是假，"
                    "必须改成**时间型盲注**（payload 里注入 SLEEP，用耗时判真假）。"
                )
        not_written = re.search(r"can't open file '([^']+)': \[Errno 2\]", err_all)
        if not_written:
            summary = summary + (
                "\n[exec_hint] 沙箱里**还没有这个文件**（"
                + not_written.group(1).rsplit("/", 1)[-1]
                + "）——`sandbox.exec` 不会替你创建它。"
                "顺序必须是：先 `workspace.write`（path=文件名，content=完整脚本），"
                "确认写入成功后再 `sandbox.exec` argv=[\"python3\",\"<同一个文件名>\"]。"
            )
        no_module = re.search(r"ModuleNotFoundError: No module named '([^']+)'", err_all)
        if no_module:
            summary = summary + (
                f"\n[exec_hint] 沙箱里没有 `{no_module.group(1)}` 这个 Python 模块。"
                "**用 `sandbox.probe` 查本沙箱装了哪些模块**（它会一次列出全部），"
                "再决定是换库还是改写成标准库（`urllib.request` / `urllib.parse` / "
                "`urllib.error` / `base64` / `time` / `json` / `re` / `hashlib` / `socket`，"
                "并发用 `concurrent.futures.ThreadPoolExecutor`）。"
            )
        missing = re.search(r"No such file or directory: '([^']+)'", outcome.error or "")
        if missing:
            summary = summary + (
                f"\n[exec_hint] 沙箱里没有 {missing.group(1)} 这个可执行文件。"
                "**用 `sandbox.probe` 查本沙箱实际有什么**（可执行文件 + Python 模块），"
                "不要靠猜：它一次返回全部可用项与缺失项。"
                "常见的替代是把要算的东西改写成 python3 脚本再跑。"
            )
        result = ToolResult(
            tool_call_id=tc_id, status=outcome.status, exit_code=outcome.exit_code,
            summary=summary or "(no output)", stdout_artifact=stdout_uri,
            stderr_artifact=stderr_uri, truncated=truncated, duration_ms=outcome.duration_ms,
            metrics={"stdout_bytes": len(outcome.stdout), "stderr_bytes": len(outcome.stderr)},
        )
        return ExecutionResult(result, raw_stdout=outcome.stdout, raw_stderr=outcome.stderr)

    # --- artifact tool ---
    def _artifact_read(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        line_range = tuple(args["line_range"]) if args.get("line_range") else None
        if line_range is None and (args.get("offset") or args.get("limit")):
            # A window over the lines: the model pages through a big artefact
            # instead of guessing a range it has not seen yet.
            start = int(args.get("offset") or 0)
            count = int(args.get("limit") or 200)
            line_range = (start, start + count)
        text = self.artifacts.read_range(
            args["artifact_ref"],
            line_range=line_range,
            byte_range=tuple(args["byte_range"]) if args.get("byte_range") else None,
            keyword=args.get("keyword"),
        )
        data = text.encode("utf-8")
        summary, truncated = self._summarize(data)
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=summary or "(empty)", truncated=truncated,
            metrics={"stdout_bytes": len(data)},
        ), raw_stdout=data)

    # --- network tool ---
    def _web_request(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        url = self._normalize_url(str(args["url"]))
        url = self._append_params(url, args.get("params"))
        if not self._url_allowed(url):
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.policy_denied,
                summary=f"web target is not in allow_targets: {url}",
            ))

        method = str(args.get("method", "GET")).upper()
        data_text = args.get("data")
        data = data_text.encode("utf-8") if data_text is not None else None
        headers = dict(args.get("headers") or {})
        raw_body = args.get("body_base64")
        if raw_body is not None:
            # A binary body (a protobuf, a raw file) cannot be written as a
            # string, and a mangled body looks exactly like a wrong endpoint.
            try:
                data = base64.b64decode(str(raw_body), validate=True)
            except (ValueError, binascii.Error):
                return ExecutionResult(ToolResult(
                    tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                    summary="body_base64 不是合法的 base64"))
        explicit_cookies = args.get("cookies")
        if isinstance(explicit_cookies, dict) and explicit_cookies:
            # The jar only carries what the target set; a level that wants a
            # forged cookie needs to send one it made up.
            pair = "; ".join(f"{k}={v}" for k, v in explicit_cookies.items())
            headers["Cookie"] = pair
        auth = args.get("basic_auth")
        if isinstance(auth, dict) and auth.get("username"):
            # Base64 of the credentials is exactly where a hand-written header
            # goes wrong: one mistyped character and every request is 401.
            raw = f"{auth.get('username', '')}:{auth.get('password', '')}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
        if data is not None:
            problem = _malformed_json_body(data, headers)
            if problem is None:
                problem = _cut_url_field(data)
            if problem is not None:
                # A half-escaped body never reaches the target: the server
                # answers with a parse error that names the symptom, not the
                # cause.  The model then keeps changing the payload.
                return ExecutionResult(ToolResult(
                    tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                    summary=problem,
                ))
        payload = args.get("json")
        if payload is not None and data is None:
            # The agent writes the object; the tool serialises it.  Escaping a
            # nested query by hand is where small models break.
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")
        if method == "POST" and data is None and args.get("params"):
            # A form posts its fields in the body.  The model wrote them into
            # the query string instead, and the server reads the body - so the
            # fields would arrive empty.  Send them in both places.
            data = urllib.parse.urlencode(
                {str(k): "" if v is None else str(v) for k, v in args["params"].items()}
            ).encode("utf-8")
            headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        timeout = int(args.get("timeout_seconds", 30))
        follow = bool(args.get("follow_redirects", True))
        handlers: list[Any] = [urllib.request.HTTPCookieProcessor(self.cookies)]
        if follow:
            handlers.append(_AllowedRedirectHandler(self._url_allowed))
        else:
            handlers.append(_NoRedirectHandler())
        opener = urllib.request.build_opener(*handlers)
        final_url = url
        try:
            response = opener.open(request, timeout=timeout)
            status_code = response.getcode()
            final_url = response.geturl()
            response_headers = dict(response.headers.items())
            body = response.read(self.max_artifact_bytes + 1)
        except urllib.error.HTTPError as exc:
            status_code = exc.code
            final_url = exc.geturl()
            response_headers = dict(exc.headers.items()) if exc.headers else {}
            body = exc.read(self.max_artifact_bytes + 1)
        except urllib.error.URLError as exc:
            status = (
                ToolStatus.timeout
                if "timed out" in str(exc.reason).lower()
                else ToolStatus.execution_error
            )
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=status,
                summary=f"web.request failed: {exc.reason}",
            ))
        except TimeoutError:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.timeout,
                summary="web.request timed out",
            ))

        artifact_truncated = len(body) > self.max_artifact_bytes
        if artifact_truncated:
            body = body[: self.max_artifact_bytes]
        preview_truncated = len(body) > self.max_output_bytes
        uri, _ = self.artifacts.put(body, "network_exchange", f"HTTP {method} {url}")
        header_text = "\n".join(f"{key}: {value}" for key, value in response_headers.items())
        preview = body[: self.max_output_bytes]
        text = preview.decode("utf-8", errors="replace")
        # Where the response actually came from.  A request to a page that
        # needs a session is answered with the login page and a 200, so the
        # model reads it as success unless the redirect is visible.
        redirect = ""
        if follow and final_url and final_url != url:
            redirect = f"final_url: {final_url}\n"
        summary = f"HTTP {status_code} {method} {url}\n{redirect}{header_text}\n\n{text}"
        summary, summary_truncated = self._summarize(summary.encode("utf-8"))
        truncated = preview_truncated or summary_truncated or artifact_truncated
        truncated_reason = (
            "artifact_limit" if artifact_truncated
            else ("model_preview_limit" if truncated else "")
        )
        return ExecutionResult(
            ToolResult(
                tool_call_id=tc_id,
                status=ToolStatus.ok,
                exit_code=status_code,
                summary=summary,
                stdout_artifact=uri,
                truncated=truncated,
                truncated_reason=truncated_reason,
                metrics={
                    "http_status": status_code,
                    "response_bytes": len(body),
                },
            ),
            raw_stdout=body,
            # Where the response actually came from: a request to a protected
            # page answers with the login page, and the form belongs to that
            # page, not to the one that was asked for.
            extra={"final_url": final_url},
        )

    def _web_upload(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        """Upload one file to an authorized target as multipart/form-data.

        The content comes from exactly one of three sources; a part name or a
        file name with a line break would inject a multipart header, so both
        are stripped down to safe characters.
        """
        url = self._normalize_url(str(args["url"]))
        if not self._url_allowed(url):
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.policy_denied,
                summary=f"web target is not in allow_targets: {url}",
            ))

        field = _safe_part(str(args.get("field", "")))
        if not field:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                summary="web.upload 需要一个合法的字段名 field",
            ))
        filename = _safe_part(str(args.get("filename") or "payload.bin")) or "payload.bin"
        content_type = str(args.get("content_type") or "application/octet-stream")
        content_type = content_type.replace("\r", "").replace("\n", "").strip()

        payload, error = self._upload_payload(args)
        if error is not None:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments, summary=error))
        if len(payload) > MAX_UPLOAD_BYTES:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                summary=f"上传内容超过上限 {MAX_UPLOAD_BYTES} 字节",
            ))

        boundary = "----ctfharness" + uuid.uuid4().hex
        body = bytearray()
        for key, value in (args.get("extra_fields") or {}).items():
            body += f"--{boundary}\r\n".encode()
            body += f'Content-Disposition: form-data; name="{_safe_part(str(key))}"\r\n\r\n'.encode()
            body += f"{value}\r\n".encode()
        body += f"--{boundary}\r\n".encode()
        body += (f'Content-Disposition: form-data; name="{field}"; '
                 f'filename="{filename}"\r\n').encode()
        body += f"Content-Type: {content_type}\r\n\r\n".encode()
        body += payload
        body += f"\r\n--{boundary}--\r\n".encode()

        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        headers.update({str(k): str(v) for k, v in (args.get("headers") or {}).items()})
        # An upload to a protected page needs the same credentials as any other
        # request: without them the target answers 401 and the file never
        # lands.
        auth = args.get("basic_auth")
        if isinstance(auth, dict) and auth.get("username"):
            raw = f"{auth.get('username', '')}:{auth.get('password', '')}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode()
        timeout = int(args.get("timeout_seconds", 30))
        follow = bool(args.get("follow_redirects", True))
        try:
            status_code, final_url, response_headers, response_body = self._open_http(
                url, data=bytes(body), headers=headers, method="POST",
                timeout=timeout, follow=follow)
        except urllib.error.URLError as exc:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                summary=f"web.upload failed: {exc.reason}",
            ))
        except TimeoutError:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.timeout,
                summary="web.upload timed out",
            ))

        artifact_truncated = len(response_body) > self.max_artifact_bytes
        if artifact_truncated:
            response_body = response_body[: self.max_artifact_bytes]
        preview_truncated = len(response_body) > self.max_output_bytes
        uri, _ = self.artifacts.put(response_body, "network_exchange", f"HTTP POST {url}")
        header_text = "\n".join(f"{key}: {value}" for key, value in response_headers.items())
        text = response_body[: self.max_output_bytes].decode("utf-8", errors="replace")
        summary = f"HTTP {status_code} POST {url} (upload {field})\n{header_text}\n\n{text}"
        summary, summary_truncated = self._summarize(summary.encode("utf-8"))
        truncated = preview_truncated or summary_truncated or artifact_truncated
        truncated_reason = (
            "artifact_limit" if artifact_truncated
            else ("model_preview_limit" if truncated else "")
        )
        return ExecutionResult(
            ToolResult(
                tool_call_id=tc_id,
                status=ToolStatus.ok,
                exit_code=status_code,
                summary=summary,
                stdout_artifact=uri,
                truncated=truncated,
                truncated_reason=truncated_reason,
                metrics={"http_status": status_code, "response_bytes": len(response_body),
                         "uploaded_bytes": len(payload)},
            ),
            raw_stdout=response_body,
        )

    def _upload_payload(self, args: dict[str, Any]) -> tuple[bytes, str | None]:
        """The bytes to upload; exactly one source has to be given."""
        import base64

        sources = [name for name in ("content", "content_base64", "workspace_path")
                   if args.get(name) is not None]
        if len(sources) != 1:
            return b"", "web.upload 需要 content / content_base64 / workspace_path 恰好一个"
        source = sources[0]
        if source == "content":
            return str(args["content"]).encode("utf-8"), None
        if source == "content_base64":
            try:
                return base64.b64decode(str(args["content_base64"]), validate=True), None
            except Exception:  # noqa: BLE001 - a bad encoding is an argument error
                return b"", "content_base64 不是合法的 base64"
        try:
            resolved = self.workspace.resolve(str(args["workspace_path"]))
        except PathEscapeError:
            return b"", "workspace_path 必须位于工作区内"
        if not resolved.is_file():
            return b"", f"workspace_path 不存在: {args['workspace_path']}"
        return resolved.read_bytes(), None

    def _url_allowed(self, url: str) -> bool:
        return target_allowed(url, self.allow_targets)

    @staticmethod
    def _append_params(url: str, params: Any) -> str:
        """Add query parameters to a URL, percent-encoded.

        A GET form submits its fields in the query string, not in a request
        body.  The model has to be able to say that, and it must not have to
        hand-encode the payload to get it right.
        """
        if not params or not isinstance(params, dict):
            return url
        parsed = urllib.parse.urlsplit(url)
        existing = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        pairs = list(existing)
        for key, value in params.items():
            if key is None:
                continue
            pairs.append((str(key), "" if value is None else str(value)))
        if not pairs:
            return url
        query = urllib.parse.urlencode(pairs, quote_via=urllib.parse.quote)
        return urllib.parse.urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path, query, parsed.fragment)
        )

    @staticmethod
    def _normalize_url(url: str) -> str:
        parsed = urllib.parse.urlsplit(url)
        path = urllib.parse.quote(parsed.path, safe="/%")
        query = urllib.parse.quote(parsed.query, safe="=&%+")
        fragment = urllib.parse.quote(parsed.fragment, safe="")
        return urllib.parse.urlunsplit(
            (parsed.scheme, parsed.netloc, path, query, fragment)
        )

    # --- deterministic auth and knowledge helpers ---
    def _open_http(
        self,
        url: str,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
        method: str = "GET",
        timeout: int = 20,
        follow: bool = True,
    ) -> tuple[int, str, dict[str, str], bytes]:
        request = urllib.request.Request(
            url, data=data, headers=headers or {}, method=method
        )
        handlers: list[Any] = [urllib.request.HTTPCookieProcessor(self.cookies)]
        handlers.append(
            _AllowedRedirectHandler(self._url_allowed) if follow else _NoRedirectHandler()
        )
        opener = urllib.request.build_opener(*handlers)
        try:
            response = opener.open(request, timeout=timeout)
            body = response.read(self.max_artifact_bytes + 1)
            return response.getcode(), response.geturl(), dict(response.headers.items()), body
        except urllib.error.HTTPError as exc:
            body = exc.read(self.max_artifact_bytes + 1) if exc.fp else b""
            return exc.code, exc.geturl(), dict(exc.headers.items()) if exc.headers else {}, body

    def _web_login(self, tc_id: str, args: dict[str, Any], default_mode: bool) -> ExecutionResult:
        from ..core.web_recon import parse_html

        url = self._normalize_url(str(args["url"]))
        if not self._url_allowed(url):
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.policy_denied,
                summary=f"login target is not in allow_targets: {url}",
            ))
        timeout = int(args.get("timeout_seconds", 20))
        try:
            status, final_url, headers, body = self._open_http(url, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                summary=f"login page fetch failed: {exc}",
            ))
        # A site that answers 401 with a Basic challenge has no login form to
        # post: the credential goes in the header, and the tool can do that.
        challenge = ""
        for key, value in headers.items():
            if str(key).lower() == "www-authenticate":
                challenge = str(value)
                break
        if status == 401 and "basic" in challenge.lower():
            return self._basic_auth_login(tc_id, url, args, default_mode)

        recon = parse_html(url, status, final_url, headers, body)
        form = next((item for item in recon.forms if any(i.type == "password" for i in item.inputs)), None)
        if form is None:
            # The model often points the tool at the form action instead of the
            # page that carries it. The form is usually at the site root, and
            # the action alone answers with 405 and no form at all.
            origin = urllib.parse.urljoin(final_url or url, "/")
            if origin.rstrip("/") != url.rstrip("/"):
                try:
                    root_status, root_final, root_headers, root_body = self._open_http(
                        origin, timeout=timeout)
                except Exception:  # noqa: BLE001 - the fallback is best effort
                    root_status = 0
                if root_status:
                    root_recon = parse_html(
                        origin, root_status, root_final or origin, root_headers, root_body)
                    root_form = next(
                        (item for item in root_recon.forms
                         if any(i.type == "password" for i in item.inputs)), None)
                    if root_form is not None:
                        url, status = origin, root_status
                        final_url, headers, body = root_final, root_headers, root_body
                        recon, form = root_recon, root_form
        if form is None:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                summary=f"no password form found at {url}",
            ))
        action = urllib.parse.urljoin(final_url or url, form.action or url)
        # The form often posts to itself ("") while the application listens on
        # a dedicated path.  When that request is refused with 405 or 404 the
        # conventional login paths are tried.
        action_candidates = [action]
        origin = urllib.parse.urlsplit(final_url or url)
        base = urllib.parse.urlunsplit((origin.scheme, origin.netloc, "", "", ""))
        for path in ("/login", "/signin", "/session", "/auth/login", "/api/login"):
            candidate = base + path
            if candidate not in action_candidates:
                action_candidates.append(candidate)
        if not self._url_allowed(action):
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.policy_denied,
                summary=f"login form action is outside allow_targets: {action}",
            ))

        candidates: list[tuple[str, str]] = []
        if default_mode:
            # The bounded default check is the tool's whole purpose, so it
            # leads: the credentials the page shows, then the privileged
            # variant of that password. A pair the model brings is one more
            # candidate, never a replacement for the defaults it would have
            # displaced, and a missing password means the page's password.
            page_password = str(recon.credentials[0][1] if recon.credentials else "demo")
            candidates.extend(recon.credentials)
            for username in ("admin", "administrator", "test"):
                if not any(u == username for u, _ in candidates):
                    candidates.append((username, page_password))
            explicit_user = str(args.get("username") or "").strip()
            explicit_password = str(args.get("password") or page_password)
            if explicit_user:
                pair = (explicit_user, explicit_password)
                if not any((u, p) == pair for u, p in candidates):
                    candidates.append(pair)
            max_attempts = max(1, min(int(args.get("max_attempts", 3)), 5))
            candidates = candidates[:max_attempts]
        else:
            candidates = [(str(args.get("username", "")), str(args.get("password", "")))]

        last_summary = ""
        for username, password in candidates:
            for action_index, target_action in enumerate(action_candidates):
                fields: dict[str, str] = {}
                for item in form.inputs:
                    name = item.name
                    if not name:
                        continue
                    lowered = name.lower()
                    if item.type == "password" or "pass" in lowered:
                        fields[name] = password
                    elif any(key in lowered for key in ("user", "email", "account", "name", "login")):
                        fields[name] = username
                    else:
                        fields[name] = item.value
                data = urllib.parse.urlencode(fields).encode("utf-8")
                try:
                    login_status, login_final, login_headers, login_body = self._open_http(
                        target_action,
                        data=data,
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                        method=(form.method or "POST").upper(),
                        timeout=timeout,
                    )
                except Exception as exc:  # noqa: BLE001
                    last_summary = f"login request failed for {username}: {exc}"
                    continue
                if login_status in (404, 405):
                    # The form points at a path the application does not
                    # serve: the real login endpoint is another one.
                    last_summary = (
                        f"login user={username} status={login_status} action={target_action}"
                    )
                    continue
                text = login_body.decode("utf-8", errors="replace")
                # The visible text is what the user sees.  A comment that mentions
                # "the profile page" must not make a failed login look successful.
                visible = parse_html(target_action, login_status, login_final, login_headers, login_body).visible_text
                lowered = visible.lower()
                error_hint = ""
                if any(part in lowered for part in ("incorrect username", "invalid credentials", "login failed", "用户名或密码错误")):
                    error_hint = "invalid credentials"
                # A login that comes back to the form it was posted from has not
                # produced a session, whatever URL the form action points at.
                left_the_form = login_final.rstrip("/") != target_action.rstrip("/")
                # A session cookie is not evidence: the login page sets one on a
                # failed attempt too.  The evidence is that the request left the
                # form, or that the page it came back with is the logged-in one.
                success = (
                    login_status < 400
                    and not error_hint
                    and (
                        left_the_form
                        or any(part in lowered for part in
                               ("logout", "dashboard", "jobs", "welcome", "欢迎", "退出"))
                    )
                )
                last_summary = (
                    f"login user={username} status={login_status} final={login_final} "
                    f"success={success} error={error_hint or 'none'} bytes={len(login_body)}"
                )
                if not success:
                    # The endpoint answered: this credential pair did not work.
                    break
                if success:
                    uri, _ = self.artifacts.put(login_body, "network_exchange", f"login {target_action}")
                    return ExecutionResult(
                        ToolResult(
                            tool_call_id=tc_id,
                            status=ToolStatus.ok,
                            exit_code=login_status,
                            summary=last_summary,
                            stdout_artifact=uri,
                            metrics={"http_status": login_status, "attempts": len(candidates)},
                        ),
                        raw_stdout=login_body,
                        extra={"success": True, "username": username, "final_url": login_final,
                               "usernames": [user for user, _ in candidates]},
                    )
        if default_mode and candidates:
            # The bounded default check is over. Saying only "login failed"
            # leaves the model with nothing to do but try the next guess, so
            # name what was tried and where to look instead.
            tried = ", ".join(f"{user}/{password}" for user, password in candidates)
            last_summary = (
                f"{last_summary or 'login failed'}\n"
                f"默认凭据已全部尝试完（{tried}），都没有登录成功。"
                "登录多半不是本题的入口，不要再猜账号：回到侦察，"
                "看页面引用的静态资源/文件端点（assets 里的 ?filename= 之类）、"
                "HTML 注释、目录列表和公开路径（robots.txt、openapi.json、目录索引），"
                "flag 常常就在不需要登录的地方。"
            )
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id,
            status=ToolStatus.execution_error,
            summary=last_summary or "login failed",
        ), extra={"success": False,
                 "usernames": [user for user, _ in candidates]})

    def _basic_auth_login(self, tc_id: str, url: str, args: dict[str, Any],
                          default_mode: bool) -> ExecutionResult:
        """Authenticate against a site that asks for HTTP Basic.

        The credential is the same either way; only the place it goes differs.
        A model that has to write the Base64 header by hand gets it wrong
        often enough that the site answers 401 for a good password.
        """
        username = str(args.get("username") or "")
        password = str(args.get("password") or "")
        timeout = int(args.get("timeout_seconds", 20))
        if not username:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                summary="这个站点用 HTTP Basic 认证，但调用没有给用户名",
            ))
        raw = f"{username}:{password}".encode()
        header = {"Authorization": "Basic " + base64.b64encode(raw).decode()}
        try:
            status, final_url, headers, body = self._open_http(
                url, headers=header, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                summary=f"basic auth request failed: {exc}",
            ))
        success = status < 400
        summary = (f"basic-auth login user={username} status={status} "
                   f"final={final_url} success={success}")
        if not success:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error, summary=summary,
            ), extra={"success": False, "username": username, "final_url": final_url,
                      "usernames": [username]})
        uri, _ = self.artifacts.put(body, "network_exchange", f"basic-auth login {url}")
        return ExecutionResult(
            ToolResult(
                tool_call_id=tc_id, status=ToolStatus.ok, exit_code=status,
                summary=summary, stdout_artifact=uri,
                metrics={"http_status": status},
            ),
            raw_stdout=body,
            extra={"success": True, "username": username, "final_url": final_url,
                   "usernames": [username]},
        )

    def _knowledge_lookup(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        if self.knowledge_manager is None:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                summary="knowledge manager is not configured",
            ))
        query = str(args["query"])
        top_k = int(args.get("top_k", 3))
        document_id = str(args.get("document_id") or "").strip()
        if document_id:
            # Reading further in a document that was already located.
            snippets = self.knowledge_manager.read_document(
                document_id, str(args.get("chunk_id") or "").strip() or None)
        else:
            snippets = self.knowledge_manager.lookup(query, top_k=top_k)
        text = "\n\n".join(item.render() for item in snippets) or "(no knowledge matched)"
        data = text.encode("utf-8")
        uri, _ = self.artifacts.put(data, "file_artifact", f"knowledge lookup: {query}")
        summary, truncated = self._summarize(data)
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id,
            status=ToolStatus.ok,
            exit_code=0,
            summary=summary,
            stdout_artifact=uri,
            truncated=truncated,
            metrics={"snippets": len(snippets)},
        ), raw_stdout=data)

    # --- skills: progressive disclosure, the body is read on demand ---
    def _skill_tool(self, tc_id: str, tool_name: str, args: dict[str, Any]) -> ExecutionResult:
        if self.skill_loader is None:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                summary="skill registry is not configured"))
        if tool_name == "skill.list":
            entries = self.skill_loader.list_entries()
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
                summary=json.dumps(entries, ensure_ascii=False)),
                extra={"entries": entries})
        skill_id = str(args.get("id", "")).strip()
        skill = self.skill_loader.read(skill_id, run_id=self.run_id)
        if skill is None:
            # A model that guesses skill ids burns a whole turn per guess.
            # Say once what exists and where the playbooks live.
            names = ", ".join(str(item.get("name") or item.get("id") or "")
                              for item in (self.skill_loader.list_entries() or [])[:20])
            lines = [
                f"unknown skill: {skill_id}",
                f"现有技能：{names or '(无)'}",
                "这一类关卡的打法在**知识库**里，用 knowledge.lookup 按查询词取：",
                "用 `knowledge.lookup` 按这一关的**形态**取打法——观察里的 "
                "`xxx_hint` 会指明该查哪一张表（判据、字段名、过滤器都在源码里，"
                "先读源码再查）。",
            ]
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                summary="\n".join(lines)))
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=json.dumps(skill, ensure_ascii=False)), extra={"skill": skill})

    # --- the authorized SSH channel (the training guide's primary access path) ---
    def _ssh_exec(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        """Run one command on an authorized SSH target.

        A task may reach its target over SSH, and a later stage of that task
        can live behind a service on the inside of it (an FTP server, for
        instance).  The credential is the task's own login, and the target has
        to be one the task authorized - the harness does not pick the command.
        """
        host = str(args.get("host", "")).strip()
        username = str(args.get("username", "")).strip()
        password = str(args.get("password", ""))
        argv = [str(item) for item in (args.get("argv") or [])]
        if not host or not username or not password or not argv:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.invalid_arguments,
                summary="ssh.exec 需要 host、username、password 和 argv",
            ))
        port = int(args.get("port", 22) or 22)
        if not self._host_allowed(host, port):
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.policy_denied,
                summary=f"ssh target is not in allow_targets: {host}:{port}",
            ))
        try:
            import paramiko
        except Exception as exc:  # noqa: BLE001
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                summary=f"ssh.exec unavailable: {exc}",
            ))
        timeout = int(args.get("timeout_seconds", 60))
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(hostname=host, port=int(args.get("port", 22) or 22),
                           username=username, password=password,
                           timeout=min(timeout, 30), allow_agent=False,
                           look_for_keys=False)
            # argv is joined the way a shell would see it; the model is told
            # to use sh -c when it needs a pipeline.
            command = " ".join(argv)
            _stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
            out = stdout.read()
            err = stderr.read()
            exit_code = stdout.channel.recv_exit_status()
        except Exception as exc:  # noqa: BLE001 - a failed login is a result, not a crash
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                summary=f"ssh.exec failed: {type(exc).__name__}: {exc}",
            ))
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass
        uri, _ = self.artifacts.put(out, "tool_output", f"ssh {username}@{host}")
        summary, truncated = self._summarize(out)
        if err:
            err_text, _ = self._summarize(err)
            summary = f"{summary}\n[stderr]\n{err_text}"
        return ExecutionResult(
            ToolResult(tool_call_id=tc_id,
                       status=ToolStatus.ok if exit_code == 0 else ToolStatus.execution_error,
                       exit_code=exit_code, summary=summary or "(no output)",
                       stdout_artifact=uri, truncated=truncated),
            raw_stdout=out, raw_stderr=err,
        )

    def _host_allowed(self, host: str, port: int | None = None) -> bool:
        """Whether `host` (and `port`, when an entry names one) is authorised.

        Entries are URLs, bare hosts or CIDR blocks, and the policy check accepts
        all three; this second gate has to agree with it. An entry that names a
        port authorises that port only - an entry like `http://h:2022` used to
        authorise ssh.exec on every port of `h`.
        """
        import ipaddress

        wanted = str(host or "").lower().strip()
        if not wanted:
            return False
        try:
            address = ipaddress.ip_address(wanted)
        except ValueError:
            address = None
        for allowed in self.allow_targets or []:
            candidate = str(allowed).lower().strip()
            if candidate == wanted:
                return True
            text = candidate if "//" in candidate else f"//{candidate}"
            parsed = urllib.parse.urlsplit(text)
            entry_host = (parsed.hostname or "").lower()
            entry_port = parsed.port
            # A bare CIDR entry: no scheme, a slash, and it parses as a network.
            network = None
            if "/" in candidate and "://" not in candidate:
                try:
                    network = ipaddress.ip_network(candidate, strict=False)
                except ValueError:
                    network = None
            host_matches = (entry_host == wanted) or (
                network is not None and address is not None and address in network)
            if not host_matches:
                continue
            if entry_port is None or port is None or int(entry_port) == int(port):
                return True
        return False
        return False

    # --- notes / todo: the result carries the change; the orchestrator logs it as an event ---
    def _state_tool(self, tc_id: str, tool_name: str, args: dict[str, Any]) -> ExecutionResult:
        def ok(text: str, **extra: Any) -> ExecutionResult:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0, summary=text), extra=extra)

        if self.state_store is None or not self.run_id:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.execution_error,
                summary=f"{tool_name} unavailable: this run has no state store"))
        kind = "todo" if tool_name.startswith("todo.") else "note"
        if tool_name.endswith(".list"):
            rows = self.state_store.todos(self.run_id) if kind == "todo" else self.state_store.notes(self.run_id)
            return ok(json.dumps(rows, ensure_ascii=False))
        text = str(args.get("text", ""))
        prefix = "TD-" if kind == "todo" else "NT-"
        entity_id = str(args.get("id") or "").strip() or prefix + uuid.uuid4().hex[:8]
        table = "todos" if kind == "todo" else "notes"
        revision = 1 + max((int(r.get("revision", 0)) for r in getattr(self.state_store, table)(self.run_id)
                            if r.get("entity_id") == entity_id), default=0)
        change = {"kind": kind, "id": entity_id, "text": text, "revision": revision}
        if kind == "todo":
            change["status"] = str(args.get("status", "pending"))
        else:
            change["refs"] = list(args.get("refs") or [])
        return ok(f"{kind} {entity_id} revision={revision}", state_change=change)

    # --- session tools ---
    def _session_open(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        try:
            sid = self.sessions.open(list(args["argv"]), args.get("cwd", "."),
                                     args.get("timeout_seconds"))
        except PathEscapeError as exc:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.policy_denied,
                summary=f"session cwd is outside the workspace: {exc}"))
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=f"session opened: {sid}（最长存活 "
                    f"{args.get('timeout_seconds', 600)} 秒）",
        ), extra={"session_id": sid})

    def _session_write(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        ok = self.sessions.write(args["session_id"], args["input"])
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id,
            status=ToolStatus.ok if ok else ToolStatus.session_lost,
            summary="accepted" if ok else "session lost",
        ), extra={"accepted": ok})

    def _session_read(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        data = self.sessions.read(
            args["session_id"], int(args.get("wait_ms", 500)), int(args.get("max_bytes", 8192))
        )
        if data is None:
            return ExecutionResult(ToolResult(
                tool_call_id=tc_id, status=ToolStatus.session_lost, summary="session lost",
            ))
        uri, _ = self.artifacts.put(data, "debugger_observation", "session.read")
        summary, truncated = self._summarize(data)
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok, exit_code=0,
            summary=summary or "(no output)", stdout_artifact=uri, truncated=truncated,
            metrics={"stdout_bytes": len(data)},
        ), raw_stdout=data)

    def _session_close(self, tc_id: str, args: dict[str, Any]) -> ExecutionResult:
        ok = self.sessions.close(args["session_id"])
        return ExecutionResult(ToolResult(
            tool_call_id=tc_id, status=ToolStatus.ok if ok else ToolStatus.session_lost,
            summary="closed" if ok else "session lost",
        ), extra={"closed": ok})


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _AllowedRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed):
        super().__init__()
        self.allowed = allowed

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self.allowed(newurl):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)
