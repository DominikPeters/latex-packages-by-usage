"""Scan LaTeX preambles for direct package declarations."""

from dataclasses import dataclass, field
import posixpath
import re


COMMENT = r"%[^\r\n]*(?:\r\n|\r|\n)?"
CONTROL = r"\\(?:[A-Za-z@]+|[^A-Za-z@])"
TOKEN = re.compile(CONTROL + "|" + COMMENT + r"|[{}]")
COMMENT_AND_INDENT = re.compile(COMMENT + r"[ \t]*")
CONTROL_OR_COMMENT = re.compile(CONTROL + "|" + COMMENT)
GAP = re.compile(r"(?:\s|" + COMMENT + r")*")
PACKAGE_COMMANDS = {r"\usepackage", r"\RequirePackage"}
CLASS_COMMANDS = {r"\documentclass", r"\documentstyle"}
DECLARATION_COMMANDS = PACKAGE_COMMANDS | CLASS_COMMANDS
INPUT_COMMANDS = {r"\input", r"\include"}
INPUT_NAME = re.compile(r'(?:"([^"\r\n]+)"|([^\s%{}\\]+))')
DOCUMENT_START = re.compile(rb"\\begin\s*\{document\}")
TEX_EXTENSIONS = {".tex", ".ltx"}
MAIN_NAMES = {"arxiv", "main", "manuscript", "ms", "paper"}
LITERAL_PACKAGE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+/-]*")
VERBATIM_ENVIRONMENTS = {"verbatim", "verbatim*", "Verbatim", "lstlisting", "minted"}
PRIMITIVE_CONDITIONALS = {
    r"\if", r"\ifcat", r"\ifnum", r"\ifdim", r"\ifodd", r"\ifvmode",
    r"\ifhmode", r"\ifmmode", r"\ifinner", r"\ifvoid", r"\ifhbox", r"\ifvbox",
    r"\ifx", r"\ifeof", r"\iftrue", r"\iffalse", r"\ifcase", r"\ifdefined",
    r"\ifcsname", r"\iffontchar", r"\ifincsname",
}
PDF_WRAPPER = re.compile(
    r"(?:\s|\\(?:newpage|clearpage|noindent)\b|\\(?:thispagestyle|pagestyle)\s*\{[^{}]*\}"
    r"|\\includepdf\b\s*(?:\[[^\]]*\]\s*)?\{[^{}]+\})*"
)


@dataclass
class Extraction:
    status: str
    packages: set[str] = field(default_factory=set)
    document_class: str = ""
    nested_declarations: int = 0
    unresolved_names: int = 0
    preamble_input_count: int = 0
    unresolved_inputs: int = 0
    main_file: str | None = None


def read_argument(text, start, opening):
    """Return a literal argument and end offset, or None and the start offset."""
    cursor = GAP.match(text, start).end()
    if not text.startswith(opening, cursor):
        return None, start
    closing = "}" if opening == "{" else "]"
    stack = [closing]
    parts = []
    cursor += 1
    while cursor < len(text):
        char = text[cursor]
        if char == "%":
            cursor = COMMENT_AND_INDENT.match(text, cursor).end()
            continue
        if char == "\\":
            token = TOKEN.match(text, cursor)
            if token:
                parts.append(token.group())
                cursor = token.end()
                continue
        if char == stack[-1]:
            stack.pop()
            if not stack:
                return "".join(parts), cursor + 1
        elif char == "{" or (char == "[" and stack[-1] == "]"):
            stack.append("}" if char == "{" else "]")
        parts.append(char)
        cursor += 1
    return None, start


def skip_false_branch(text, start):
    depth = 1
    for token in TOKEN.finditer(text, start):
        command = token.group()
        if command in PRIMITIVE_CONDITIONALS:
            depth += 1
        elif command == r"\fi":
            depth -= 1
            if depth == 0:
                return token.end()
        elif command == r"\else" and depth == 1:
            return token.end()
    return len(text)


def is_pdf_wrapper(text, start):
    end = text.find(r"\end{document}", start)
    if end == -1 or end - start > 4000:
        return False
    body = CONTROL_OR_COMMENT.sub(
        lambda token: "\n" if token.group().startswith("%") else token.group(),
        text[start:end],
    )
    return r"\includepdf" in body and PDF_WRAPPER.fullmatch(body) is not None


def input_argument(text, start, command):
    argument, end = read_argument(text, start, "{")
    if argument is not None or command != r"\input":
        return argument, end
    match = INPUT_NAME.match(text, GAP.match(text, start).end())
    return (match.group(1) or match.group(2), match.end()) if match else (None, start)


def decode(content):
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("latin-1")


def find_input(name, files, main_file, current_file):
    if not name or name.startswith("/") or any(char in name for char in "\\{}#~$|\n\r"):
        return None
    locations = (posixpath.dirname(main_file), "", posixpath.dirname(current_file))
    for location in dict.fromkeys(locations):
        target = posixpath.normpath(posixpath.join(location, name))
        if target == ".." or target.startswith("../"):
            continue
        if target in files:
            return target
        if target + ".tex" in files:
            return target + ".tex"
    return None


def extract(text, resolution, *, files=None, main_file=None):
    if text.lstrip().startswith("%auto-ignore"):
        return Extraction("withdrawal_stub")
    if resolution == "fallback":
        return Extraction("unresolved_main_file")

    result = Extraction("no_document_boundary", main_file=main_file)
    depth = 0

    def scan(text, current_file, active):
        nonlocal depth
        cursor = 0
        while token := TOKEN.search(text, cursor):
            command = token.group()
            cursor = token.end()
            if command == "{":
                depth += 1
            elif command == "}":
                depth = max(0, depth - 1)
            elif command == r"\iffalse":
                cursor = skip_false_branch(text, cursor)
            elif command == r"\verb":
                inline_start = cursor + int(text.startswith("*", cursor))
                if inline_start < len(text) and not text[inline_start].isspace():
                    inline_end = text.find(text[inline_start], inline_start + 1)
                    newline = text.find("\n", inline_start + 1)
                    if inline_end != -1 and (newline == -1 or inline_end < newline):
                        cursor = inline_end + 1
            elif command == r"\begin":
                environment, end = read_argument(text, cursor, "{")
                if environment in VERBATIM_ENVIRONMENTS:
                    terminator = r"\end{" + environment + "}"
                    raw_end = text.find(terminator, end)
                    cursor = raw_end + len(terminator) if raw_end != -1 else len(text)
                elif environment == "document" and depth == 0:
                    if result.document_class:
                        result.status = "pdf_wrapper" if is_pdf_wrapper(text, end) else "eligible"
                    return True
            elif command in PACKAGE_COMMANDS and depth:
                result.nested_declarations += 1
            elif depth == 0 and command == r"\endinput" and files is not None:
                break
            elif depth == 0 and command in INPUT_COMMANDS:
                result.preamble_input_count += 1
                argument, cursor = input_argument(text, cursor, command)
                if files is not None:
                    target = find_input((argument or "").strip(), files, main_file, current_file)
                    if not target or target in active or len(active) >= 64:
                        result.unresolved_inputs += 1
                    elif scan(decode(files[target]), target, (*active, target)):
                        return True
            elif depth == 0 and command in DECLARATION_COMMANDS:
                _, argument_start = read_argument(text, cursor, "[")
                argument, cursor = read_argument(text, argument_start, "{")
                if command in CLASS_COMMANDS:
                    if argument and not result.document_class:
                        result.document_class = argument.strip()
                else:
                    if argument is None:
                        result.unresolved_names += 1
                    for raw_name in (argument or "").split(","):
                        name = raw_name.strip()
                        if LITERAL_PACKAGE.fullmatch(name):
                            result.packages.add(name.removesuffix(".sty"))
                        elif name:
                            result.unresolved_names += 1
        return False

    scan(text, main_file, (main_file,))
    if result.status != "eligible":
        result.packages.clear()
    return result


def extract_submission(files, main_file=None):
    """Find a main source file and scan its preamble with local includes."""
    if main_file in files:
        provided = extract(decode(files[main_file]), "single", files=files, main_file=main_file)
        if provided.status == "eligible":
            return provided

    candidates = []
    excluded = set()
    for path, content in files.items():
        if posixpath.splitext(path)[1].lower() not in TEX_EXTENSIONS or "anc" in path.split("/")[:-1]:
            continue
        if content.lstrip().startswith(b"%auto-ignore"):
            excluded.add("withdrawal_stub")
            continue
        if b"\\documentclass" not in content and b"\\documentstyle" not in content:
            if not DOCUMENT_START.search(content):
                continue
        result = extract(decode(content), "single", files=files, main_file=path)
        if result.status != "eligible":
            excluded.add(result.status)
            continue
        stem = posixpath.splitext(posixpath.basename(path))[0]
        rank = path.count("/"), stem.lower() not in MAIN_NAMES
        candidates.append((rank, result))
    if not candidates:
        for status in ("pdf_wrapper", "withdrawal_stub"):
            if status in excluded:
                return Extraction(status)
        return Extraction("no_document_boundary" if any(
            posixpath.splitext(path)[1].lower() in TEX_EXTENSIONS for path in files
        ) else "no_tex_document")
    candidates.sort(key=lambda item: (item[0], item[1].unresolved_inputs, item[1].main_file))
    rank, best = candidates[0]
    for other_rank, other in candidates[1:]:
        if other_rank != rank:
            break
        if other.packages != best.packages or other.document_class != best.document_class:
            return Extraction("unresolved_main_file")
    return best
