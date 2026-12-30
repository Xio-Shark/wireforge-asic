"""WireForge v0.3 assembler. Images are sequences of up to 512 unsigned words."""

import argparse
import ast
from dataclasses import dataclass
import operator
from pathlib import Path
import re
import struct


class AssemblyError(ValueError):
    pass


@dataclass(frozen=True)
class Field:
    shift: int
    limit: int
    names: tuple = ()
    optional: bool = False

    @property
    def mask(self):
        return ((1 << self.limit.bit_length()) - 1) << self.shift


REGS = ("R0", "R1", "R2", "R3")
RD, RS = Field(10, 3, REGS), Field(8, 3, REGS)
ADDR = Field(0, 511)
BIT, OPT_BIT = Field(0, 1), Field(0, 1, optional=True)
IMM4 = Field(0, 15)
EVENT, TIMEOUT = Field(0, 3), Field(0, 63, optional=True)
COND = Field(9, 7, ("Z", "NZ", "C", "NC", "TO", "TX_VALID", "XRX_VALID", "RX_NOT_FULL"))
MODE = Field(10, 3, ("LOW", "HIGH", "RISING", "FALLING"))
MASK = Field(2, 63)
# Each entry fixes all non-operand bits, including the canonical zero padding.
FORMS = {
    "NOP": (0x0000,),
    "HALT": (0x0100,),
    "IRQ": (0x0200,),
    "RET": (0x0300,),
    "TRIG": (0x0400, EVENT),
    "WAIT_EVT": (0x0500, EVENT, Field(2, 63, optional=True)),
    "CLR_EVT": (0x0600, EVENT),
    "CLR_FAULT": (0x0700,),
    "DELAY": (0x1000, Field(0, 4095)),
    "MOVI": (0x2000, RD, ADDR, Field(9, 1, optional=True)),
    "PIN_SET": (0x5000, Field(4, 7), Field(0, 3)),
    "PIN_GET": (0x5100, RD, Field(4, 11)),
    "PIN_WR_BUS": (0x5200, RD),
    "PIN_RD_BUS": (0x5300, RD),
    "WAIT_PIN": (0x6000, MODE, Field(6, 11), TIMEOUT),
    "JMP": (0x7000, ADDR),
    "BR": (0x8000, COND, ADDR),
    "CALL": (0x9000, ADDR),
    "DJNZ": (0xA000, RD, ADDR),
    "TX_POP": (0xB000, RD),
    "RX_PUSH": (0xB100, RD),
    "XGET": (0xB200, RD),
    "XPUT": (0xB300, RD),
    "CRC_RST": (0xC000,),
    "CRC_FEED_BIT": (0xC100, RD),
    "CRC_RD_LO": (0xC200, RD),
    "CRC_RD_HI": (0xC300, RD),
    "DM_ADDR": (0xD000, RS),
    "DM_LD_LO": (0xD010, RD, OPT_BIT),
    "DM_LD_HI": (0xD020, RD),
    "DM_ST_LO": (0xD030, RS),
    "DM_ST_HI": (0xD040, RS, OPT_BIT),
    "CAP_CTL": (0xD050, IMM4),
    "CAP_CNT": (0xD060, RD),
    "DL_SET_P": (0xE000, RD),
    "DL_SYNC": (0xE100,),
    "WAIT_DL": (0xE200,),
    "TIM_RD": (0xE300, RD, OPT_BIT),
    "AUX_SET": (0xF000, MASK, BIT),
    "AUX_WR": (0xF100, RD),
    "PIN_MASK_OUT": (0xF200, RD, MASK),
    "PIN_MASK_OE": (0xF300, RD, MASK),
}
ALU = "MOV ADD SUB AND OR XOR CMP SHL SHR ADDI SUBI ANDI ORI NOT BITT BSWAP".split()
for fn, name in enumerate(ALU):
    arg = () if name == "NOT" else (RS if fn < 7 else OPT_BIT if fn == 15 else IMM4,)
    FORMS[name] = (0x3000 | fn << 4, RD, *arg)

SHIFTS = "SHOUT_LSB SHOUT_MSB SHIN_LSB SHIN_MSB SHOUT_DIFF SHIN_DIFF".split()
DIR, OD = Field(9, 1, optional=True), Field(8, 1, optional=True)
for fn, name in enumerate(SHIFTS):
    limit = (7, 7, 11, 11, 6, 6)[fn]
    FORMS[name] = (0x4000 | fn, RD, Field(4, limit), DIR, OD)

CRC_LITERAL = (0xC180, BIT)
DECODE = [[] for _ in range(16)]
for name, (base, *fields) in [*FORMS.items(), ("CRC_FEED_BIT", CRC_LITERAL)]:
    fixed = 0xFFFF ^ sum(field.mask for field in fields)
    DECODE[base >> 12].append((name, base, fixed, fields))


BIT_OPS = {
    ast.BitAnd: operator.and_,
    ast.BitOr: operator.or_,
    ast.BitXor: operator.xor,
    ast.RShift: operator.rshift,
}


def _expression(node, resolve):
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, int)
        and not isinstance(node.value, bool)
    ):
        return node.value
    if isinstance(node, ast.Name):
        return resolve(node.id.upper())
    if isinstance(node, ast.BinOp) and type(node.op) in BIT_OPS:
        return BIT_OPS[type(node.op)](
            _expression(node.left, resolve), _expression(node.right, resolve)
        )
    raise AssemblyError("unsupported integer expression")


def _number(token, resolve):
    token = token.removeprefix("#").strip()
    if re.fullmatch(r"[a-zA-Z_]\w*", token):
        return resolve(token.upper())
    try:
        return int(token, 0)
    except ValueError:
        try:
            return _expression(ast.parse(token, mode="eval").body, resolve)
        except SyntaxError:
            raise AssemblyError(f"invalid operand {token!r}") from None


def _encode(name, args, resolve):
    if name == ".WORD":
        form = (0, Field(0, 65535))
    elif name not in FORMS:
        raise AssemblyError(f"unknown mnemonic {name!r}")
    elif name == "CRC_FEED_BIT" and args and args[0].upper() not in REGS:
        form = CRC_LITERAL
    else:
        form = FORMS[name]
    word, *fields = form
    if not sum(not f.optional for f in fields) <= len(args) <= len(fields):
        raise AssemblyError(f"wrong operand count for {name}")
    for field, token in zip(fields, args):
        key = token.upper()
        if key in field.names:
            value = field.names.index(key)
        elif field.names == REGS:
            raise AssemblyError(f"expected R0..R3, got {token!r}")
        else:
            value = _number(token, resolve)
        if not 0 <= value <= field.limit:
            raise AssemblyError(f"{token} outside 0..{field.limit} for {name}")
        word |= value << field.shift
    return word


def assemble(source, defines=None):
    """Assemble one core. defines overrides declared .equ defaults by name."""
    symbols, constants, code = {}, {}, []
    overrides = {k.upper(): v for k, v in (defines or {}).items()}
    identifier = r"[A-Za-z_]\w*"

    def declare(key):
        if not re.fullmatch(identifier, key):
            raise AssemblyError(f"invalid symbol {key!r}")
        if key in symbols or key in constants:
            raise AssemblyError(f"duplicate symbol {key}")

    resolving = set()

    def resolve(key):
        if key not in symbols:
            if key not in constants:
                raise AssemblyError(f"undefined symbol {key}")
            if key in resolving:
                raise AssemblyError(f"cyclic .equ {key}")
            resolving.add(key)
            _, token = constants[key]
            symbols[key] = _number(token, resolve)
            resolving.remove(key)
        return symbols[key]

    line_no = 0
    try:
        for line_no, raw in enumerate(source.splitlines(), 1):
            line = re.split(r";|//", raw, 1)[0].strip()
            if not line or line.startswith("#"):
                continue
            label = re.match(rf"({identifier})\s*:", line)
            if label:
                key = label[1].upper()
                declare(key)
                symbols[key] = len(code)
                line = line[label.end() :].strip()
                if not line:
                    continue
            parts = line.split(None, 1)
            name = parts[0].upper()
            rest = parts[1] if len(parts) == 2 else ""
            args = [a.strip() for a in rest.split(",")] if rest else []
            if name == ".EQU":
                if len(args) == 1:
                    args = rest.split()
                if len(args) != 2:
                    raise AssemblyError("expected .equ NAME, value")
                key = args[0].upper()
                declare(key)
                token = args[1].removeprefix("#").strip()
                if token.startswith("#"):
                    raise AssemblyError("invalid .equ")
                if key in overrides:
                    token = str(overrides.pop(key))
                constants[key] = (line_no, token)
            else:
                if len(code) == 512:
                    raise AssemblyError("image exceeds 512 words")
                code.append((line_no, name, args))
        for key, (line_no, _) in constants.items():
            resolve(key)
        words = []
        for line_no, name, args in code:
            words.append(_encode(name, args, resolve))
    except (ValueError, RecursionError) as exc:
        raise AssemblyError(f"line {line_no}: {exc}") from None
    if overrides:
        raise AssemblyError(f"no .equ declaration for {', '.join(overrides)}")
    return words


def disassemble_word(word):
    if not 0 <= word <= 65535:
        raise ValueError("expected a 16-bit word")
    for name, base, fixed, fields in DECODE[word >> 12]:
        if word & fixed != base:
            continue
        args = []
        for field in fields:
            value = (word & field.mask) >> field.shift
            if value > field.limit:
                break
            args.append(field.names[value] if field.names else f"#{value}")
        else:
            # Only omit trailing defaults. A zero dir before od=1 is significant.
            while args and fields[len(args) - 1].optional and args[-1] == "#0":
                args.pop()
            return name + (" " + ", ".join(args) if args else "")
    return f".word 0x{word:04X}"


def disassemble(words):
    """Disassemble any bit pattern losslessly, including noncanonical padding."""
    if isinstance(words, int):
        return disassemble_word(words)
    return "\n".join(map(disassemble_word, words))


def _check_image(words):
    if (
        not isinstance(words, (list, tuple))
        or len(words) > 512
        or any(not isinstance(w, int) or not 0 <= w <= 65535 for w in words)
    ):
        raise ValueError("invalid 512x16 image")


def export_image(path, words):
    path = Path(path)
    _check_image(words)
    if path.suffix == ".bin":
        path.write_bytes(struct.pack(f">{len(words)}H", *words))
    elif path.suffix == ".hex":
        path.write_text("".join(f"{w:04x}\n" for w in words))
    elif path.suffix == ".py":
        path.write_text(f"{list(words)!r}\n")
    else:
        raise ValueError("expected .bin, .hex or .py")


def read_image(path):
    path = Path(path)
    if path.suffix == ".bin":
        words = [w for (w,) in struct.iter_unpack(">H", path.read_bytes())]
    elif path.suffix == ".hex":
        words = [int(w, 16) for w in path.read_text().split()]
    elif path.suffix == ".py":
        words = ast.literal_eval(path.read_text())
    else:
        raise ValueError("expected .bin, .hex or .py")
    _check_image(words)
    return list(words)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("core0", type=Path)
    parser.add_argument("--core1", type=Path)
    parser.add_argument("-o", "--output", type=Path, help="image prefix")
    parser.add_argument("-f", "--format", choices=("hex", "bin", "py", "all"), default="hex")
    parser.add_argument("-D", dest="defines", action="append", default=[], metavar="NAME=INT")
    parser.add_argument("-d", "--disassemble", action="store_true")
    args = parser.parse_args()
    path = args.core0
    try:
        if args.disassemble:
            print(disassemble(read_image(args.core0)))
            return
        if not args.output:
            parser.error("assembly requires -o PREFIX")
        defines = {}
        for item in args.defines:
            key, val = item.split("=", 1)
            defines[key] = int(val, 0)
        images = []
        for path in (args.core0, args.core1):
            if path:
                images.append(assemble(path.read_text(), defines))
        formats = ("hex", "bin", "py") if args.format == "all" else (args.format,)
        for i, words in enumerate(images):
            for ext in formats:
                export_image(f"{args.output}.imem{i}.{ext}", words)
    except (ValueError, OSError, SyntaxError, struct.error) as exc:
        parser.error(f"{path}: {exc}")


if __name__ == "__main__":
    main()
