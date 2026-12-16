#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Arabic Command Compiler  (CS 321 - System Programming - Tiny Project)

Pipeline:
  Source -> Lexical Analysis -> Syntax Analysis -> Semantic Analysis (+ Symbol Table)
         -> Intermediate Code -> Code Generation (Python) -> Interpreter

Usage:
  python arabic_compiler.py program.txt          # show all phases + run
  python arabic_compiler.py program.txt --quiet  # only errors / program output
"""
import re
import sys
import argparse
from collections import namedtuple

Token = namedtuple("Token", "type value line col")
Stmt = namedtuple("Stmt", "op args line")      # args = list of Token


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
def normalize(text):
    """Remove tashkeel/tatweel and unify alef / ya forms so 'إجمع' == 'اجمع'."""
    text = re.sub("[\u064B-\u0652\u0670\u0640]", "", text)
    text = re.sub("[أإآٱ]", "ا", text)
    return text.replace("ى", "ي")


# Arabic keyword -> operation name (keywords are stored normalized)
KEYWORDS = {normalize(k): v for k, v in {
    "عرف": "DECLARE",
    "اجمع": "ADD",
    "اطرح": "SUB",
    "اضرب": "MUL",
    "اطبع": "PRINT",
    "انتهى": "END",
}.items()}


# Arabic letter -> Latin name used in the Intermediate Code
# (س -> S and ص -> P follow the example in the project sheet)
TRANSLIT = {
    "ا": "A", "ب": "B", "ت": "T", "ث": "TH", "ج": "J", "ح": "H", "خ": "KH",
    "د": "D", "ذ": "DH", "ر": "R", "ز": "Z", "س": "S", "ش": "SH", "ص": "P",
    "ض": "DD", "ط": "TT", "ظ": "ZZ", "ع": "E", "غ": "GH", "ف": "F", "ق": "Q",
    "ك": "K", "ل": "L", "م": "M", "ن": "N", "ه": "HA", "و": "W", "ي": "Y",
    "ة": "H", "ء": "A", "ئ": "Y", "ؤ": "W",
}


def to_latin(name):
    out = ""
    for ch in name:
        if ch.isdigit():
            out += str(int(ch))
        elif ch in TRANSLIT:
            out += TRANSLIT[ch]
        elif ch.isascii():
            out += ch.upper()
        else:
            out += "X"
    return out


# ----------------------------------------------------------------------------
# Phase 1: Lexical Analysis
# ----------------------------------------------------------------------------
TOKEN_RE = re.compile(r"""
      (?P<SPACE>\s+)
    | (?P<NUMBER>\d+)             # also matches Arabic-Indic digits ٠-٩
    | (?P<WORD>[^\W\d]\w*)        # Arabic / Latin letters, digits, underscore
    | (?P<ASSIGN>=)
    | (?P<BAD>.)
""", re.VERBOSE)


def lex(lines, errors):
    """Return a list of (line_no, [tokens]) for every non-empty line."""
    result = []
    for no, raw in enumerate(lines, start=1):
        text = normalize(raw.split("#")[0])          # '#' starts a comment
        if not text.strip():
            continue
        toks, bad = [], False
        for m in TOKEN_RE.finditer(text):
            kind, val = m.lastgroup, m.group()
            if kind == "SPACE":
                continue
            if kind == "BAD":
                errors.append((no, f"Lexical Error: Invalid Character '{val}'"))
                bad = True
                break
            if kind == "WORD" and val in KEYWORDS:
                kind = "KEYWORD"
            toks.append(Token(kind, val, no, m.start() + 1))
        if bad:
            continue
        # A line must start with a known command, or be an assignment (has '=')
        if toks[0].type == "WORD" and not any(t.type == "ASSIGN" for t in toks):
            errors.append((no, "Lexical Error: Unknown Command"))
            continue
        result.append((no, toks))
    return result


# ----------------------------------------------------------------------------
# Phase 2: Syntax Analysis (Parser)
#   program    -> statement* END
#   statement  -> عرف ID | ID = (NUMBER | ID) | اجمع ID ID | اطرح ID ID | اضرب ID ID | اطبع ID
# ----------------------------------------------------------------------------
def parse(lexed, lines, errors):
    stmts, ended, after_end = [], False, False
    for no, toks in lexed:
        first, args = toks[0], toks[1:]
        stmt, err = None, None

        if first.type == "KEYWORD":
            op = KEYWORDS[first.value]
            if op == "DECLARE":
                if len(args) == 1 and args[0].type == "WORD":
                    stmt = Stmt("DECLARE", args, no)
                else:
                    err = "Invalid Declaration Statement"
            elif op in ("ADD", "SUB", "MUL"):
                if len(args) == 2 and all(a.type == "WORD" for a in args):
                    stmt = Stmt(op, args, no)
                else:
                    err = {"ADD": "Invalid Add Statement",
                           "SUB": "Invalid Subtract Statement",
                           "MUL": "Invalid Multiply Statement"}[op]
            elif op == "PRINT":
                if len(args) == 1 and args[0].type == "WORD":
                    stmt = Stmt("PRINT", args, no)
                else:
                    err = "Invalid Print Statement"
            elif op == "END":
                if not args:
                    stmt = Stmt("END", [], no)
                else:
                    err = "Invalid End Statement"
        elif first.type == "WORD":                     # assignment:  ID = value
            if (len(toks) == 3 and toks[1].type == "ASSIGN"
                    and toks[2].type in ("NUMBER", "WORD")):
                stmt = Stmt("ASSIGN", [toks[0], toks[2]], no)
            else:
                err = "Invalid Assignment Statement"
        else:                                          # starts with number or '='
            err = ("Invalid Assignment Statement"
                   if any(t.type == "ASSIGN" for t in toks) else "Invalid Statement")

        if err:
            errors.append((no, f"Syntax Error: {err}"))
            continue
        if after_end:
            print(f"Warning [Line {no}]: statement after 'انتهى' is ignored")
            continue
        stmts.append(stmt)
        if stmt.op == "END":
            ended, after_end = True, True

    if not ended:
        last = lexed[-1][0] if lexed else 1
        errors.append((last, "Syntax Error: Missing 'انتهى' at the end of the program"))
    return stmts


# ----------------------------------------------------------------------------
# Phase 3: Semantic Analysis + Symbol Table
# ----------------------------------------------------------------------------
def analyze(stmts, errors, check_init=True):
    symtab = {}        # name -> {"line", "initialized", "ir": Latin name for the IR}
    used_ir = set()

    def use(tok, line):
        name = tok.value
        if name not in symtab:
            errors.append((line, f"Semantic Error: Variable {name} is not declared"))
            return False
        if check_init and not symtab[name]["initialized"]:
            errors.append((line, f"Semantic Error: Variable {name} is used before assignment"))
            return False
        return True

    for s in stmts:
        if s.op == "DECLARE":
            name = s.args[0].value
            if name in symtab:
                errors.append((s.line, f"Semantic Error: Variable {name} is already declared"))
            else:
                base = to_latin(name)
                ir_name, n = base, 2
                while ir_name in used_ir:          # keep IR names unique
                    ir_name, n = f"{base}{n}", n + 1
                used_ir.add(ir_name)
                symtab[name] = {"line": s.line, "initialized": False, "ir": ir_name}
        elif s.op == "ASSIGN":
            target, src = s.args
            if target.value not in symtab:
                errors.append((s.line, f"Semantic Error: Variable {target.value} is not declared"))
            if src.type == "WORD":
                use(src, s.line)
            if target.value in symtab:
                symtab[target.value]["initialized"] = True
        elif s.op in ("ADD", "SUB", "MUL"):
            for a in s.args:
                use(a, s.line)
        elif s.op == "PRINT":
            use(s.args[0], s.line)
    return symtab


# ----------------------------------------------------------------------------
# Phase 4: Intermediate Code Generation   (instr = (OP, a, b))
# ----------------------------------------------------------------------------
def gen_ir(stmts, symtab):
    ir = []
    n = lambda tok: symtab[tok.value]["ir"]       # Arabic name -> IR name
    for s in stmts:
        if s.op == "DECLARE":
            ir.append(("DECLARE", n(s.args[0])))
        elif s.op == "ASSIGN":
            t, v = s.args
            ir.append(("MOV", n(t), int(v.value) if v.type == "NUMBER" else n(v)))
        elif s.op in ("ADD", "SUB", "MUL"):
            ir.append((s.op, n(s.args[0]), n(s.args[1])))
        elif s.op == "PRINT":
            ir.append(("PRINT", n(s.args[0])))
        # END produces no instruction: the program simply stops
    return ir


def ir_to_text(ins):
    return ins[0] + ((" " + ", ".join(str(x) for x in ins[1:])) if len(ins) > 1 else "")


# ----------------------------------------------------------------------------
# Phase 5: Code Generation (target = Python source)
# ----------------------------------------------------------------------------
def gen_python(ir, names):
    v = lambda n: "v_" + n       # prefix avoids clashes with Python keywords
    out = []
    for ins in ir:
        op = ins[0]
        if op == "DECLARE":
            out.append(f"{v(ins[1])} = 0")
        elif op == "MOV":
            src = ins[2] if isinstance(ins[2], int) else v(ins[2])
            out.append(f"{v(ins[1])} = {src}")
        elif op == "ADD":
            out.append(f"{v(ins[1])} = {v(ins[1])} + {v(ins[2])}")
        elif op == "SUB":
            out.append(f"{v(ins[1])} = {v(ins[1])} - {v(ins[2])}")
        elif op == "MUL":
            out.append(f"{v(ins[1])} = {v(ins[1])} * {v(ins[2])}")
        elif op == "PRINT":
            out.append(f"print({names[ins[1]]!r}, '=', {v(ins[1])})")
    return "\n".join(out)


# ----------------------------------------------------------------------------
# Interpreter: executes the intermediate code directly
# ----------------------------------------------------------------------------
def interpret(ir, names):
    mem, output = {}, []
    val = lambda x: x if isinstance(x, int) else mem[x]
    for ins in ir:
        op = ins[0]
        if op == "DECLARE":
            mem[ins[1]] = 0
        elif op == "MOV":
            mem[ins[1]] = val(ins[2])
        elif op == "ADD":
            mem[ins[1]] += mem[ins[2]]
        elif op == "SUB":
            mem[ins[1]] -= mem[ins[2]]
        elif op == "MUL":
            mem[ins[1]] *= mem[ins[2]]
        elif op == "PRINT":
            output.append(f"{names[ins[1]]} = {mem[ins[1]]}")
    return output, mem


# ----------------------------------------------------------------------------
# Driver
# ----------------------------------------------------------------------------
def header(title):
    print(f"\n{'=' * 8} {title} {'=' * 8}")


def compile_and_run(source, quiet=False):
    lines = source.splitlines()
    errors = []

    lexed = lex(lines, errors)
    n_lex = len(errors)
    if not quiet:
        header("1) Lexical Analysis (Tokens)")
        print(f"{'Line':<6}{'Type':<10}Value")
        for _, toks in lexed:
            for t in toks:
                print(f"{t.line:<6}{t.type:<10}{t.value}")

    stmts = parse(lexed, lines, errors)
    n_syn = len(errors)
    if not quiet:
        header("2) Syntax Analysis (Parsed statements)")
        for s in stmts:
            print(f"Line {s.line}: {s.op} " + " ".join(a.value for a in s.args))

    symtab = analyze(stmts, errors, check_init=(n_syn == 0))
    if not quiet:
        header("3) Symbol Table")
        print(f"{'Name':<12}{'IR name':<10}{'Declared@line':<16}Initialized")
        for name, info in symtab.items():
            print(f"{name:<12}{info['ir']:<10}{info['line']:<16}{info['initialized']}")
        header("4) Semantic Analysis")
        print("OK - no semantic errors" if len(errors) == n_syn else "Semantic errors found (see below)")

    if errors:
        header("Errors")
        for no, msg in sorted(errors, key=lambda e: e[0]):
            src = lines[no - 1].strip() if no - 1 < len(lines) else ""
            print(f"[Line {no}] {msg}    >>  {src}")
        print(f"\nCompilation failed: {len(errors)} error(s). Program was NOT executed.")
        return False

    ir = gen_ir(stmts, symtab)
    names = {info["ir"]: name for name, info in symtab.items()}
    if not quiet:
        header("5) Intermediate Code (Arabic Command -> Intermediate Code)")
        print(f"{'Arabic Command':<22}| Intermediate Code")
        print("-" * 22 + "+" + "-" * 24)
        for st in stmts:
            code = gen_ir([st], symtab)           # IR generated for this one command
            text = "; ".join(ir_to_text(i) for i in code) or "(no instruction)"
            src = lines[st.line - 1].split("#")[0].strip()
            print(f"{src:<22}| {text}")
        header("6) Code Generation (Python target)")
        print(gen_python(ir, names))

    output, _ = interpret(ir, names)
    header("Program Output")
    print("\n".join(output) if output else "(no output)")
    return True


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="Arabic Command Compiler")
    ap.add_argument("file", nargs="?", help="source file (UTF-8). If omitted, reads stdin")
    ap.add_argument("-q", "--quiet", action="store_true", help="hide compiler phases")
    args = ap.parse_args()

    if args.file:
        with open(args.file, encoding="utf-8-sig") as f:
            source = f.read()
    else:
        print("اكتب البرنامج (انهِ بـ Ctrl+Z ثم Enter على ويندوز / Ctrl+D على لينكس):")
        source = sys.stdin.read()
    ok = compile_and_run(source, args.quiet)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
