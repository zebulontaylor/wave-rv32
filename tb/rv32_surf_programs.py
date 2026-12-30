"""RV32 test images. Branch and jump displacements are in bytes."""

from pathlib import Path
from random import Random
import re
import struct
import subprocess
import tempfile

SEED = 0x513A2026
HERE = Path(__file__).parent


def reg(name, rd, a, b):
    f3 = ("add", "sll", "slt", "sltu", "xor", "srl", "or", "and")
    alt = {"sub": "add", "sra": "srl"}
    return ((name in alt) << 30 | b << 20 | a << 15
            | f3.index(alt.get(name, name)) << 12 | rd << 7 | 0x33)


def imm(name, rd, a, value):
    f3 = ("addi", "slli", "slti", "sltiu", "xori", "srli", "ori", "andi")
    if name == "srai":
        name, value = "srli", 0x400 | value
    code = {"lw": 0x2003, "jalr": 0x67}
    low = code[name] if name in code else (f3.index(name) << 12 | 0x13)
    return (value & 4095) << 20 | a << 15 | rd << 7 | low


def store(data, base, offset):
    return ((offset & 0xfe0) << 20 | data << 20 | base << 15
            | (offset & 31) << 7 | 0x2023)


def branch(name, a, b, offset):
    f3 = ("beq", "bne", None, None, "blt", "bge", "bltu", "bgeu")
    return ((offset & 4096) << 19 | (offset & 0x7e0) << 20 | b << 20 | a << 15
            | f3.index(name) << 12 | (offset & 30) << 7 | (offset & 2048) >> 4 | 0x63)


def jal(rd, offset):
    return ((offset & 0x100000) << 11 | (offset & 0x7fe) << 20 | (offset & 2048) << 9
            | (offset & 0xff000) | rd << 7 | 0x6f)


def independent():
    """Keep the source and destination sets disjoint during the dense burst."""
    rng = Random(SEED)
    words = [rng.getrandbits(20) << 12 | rd << 7 | 0x37 for rd in range(16, 29)]
    words += [imm("ori", 29, 0, 1), imm("xori", 30, 0, -1), 0x80000fb7]
    burst = [
        reg("add", 1, 30, 29), reg("sub", 2, 0, 29),
        imm("addi", 3, 31, -1), reg("sub", 4, 29, 30),
        reg("add", 5, 31, 31), reg("sub", 6, 31, 29),
        imm("addi", 7, 30, -2048), reg("sub", 8, 29, 31),
        reg("add", 9, 30, 31), imm("addi", 10, 0, 2047),
        reg("sub", 11, 30, 30), reg("add", 12, 31, 29),
        imm("addi", 13, 30, 1), reg("sub", 14, 0, 31),
        reg("add", 15, 29, 31), reg("sub", 0, 0, 29),
    ]
    for i in range(len(burst), 10240):
        rd, a = i % 16, rng.randrange(16, 32)
        if i % 3 == 0:
            burst.append(imm("addi", rd, a, rng.randrange(-2048, 2048)))
        else:
            burst.append(reg("sub" if i % 3 == 1 else "add", rd, a, rng.randrange(16, 32)))
    return words + burst


def directed():
    words = [
        # A pending writer hides a ready value. Then reverse their ages.
        imm("ori", 1, 0, 3), imm("addi", 1, 0, -7), reg("add", 2, 1, 1),
        imm("lw", 1, 0, 0), imm("xori", 1, 0, -4), reg("sub", 3, 1, 2),
        imm("addi", 4, 0, 8), imm("lw", 4, 0, 4), reg("xor", 5, 3, 4),
        imm("addi", 0, 5, 7), imm("lw", 0, 0, 4), reg("add", 6, 0, 0),
        # Both address and data come from older writers, including WB to SW.
        imm("addi", 7, 0, 64), store(7, 7, -64), imm("lw", 8, 7, -64),
        store(8, 7, -60), imm("lw", 9, 0, 4), imm("lw", 10, 9, -64),
        imm("addi", 11, 10, -1), store(11, 7, -56), imm("lw", 12, 0, 8),
        branch("beq", 11, 12, 12), store(0, 0, 12), imm("lw", 11, 0, 12),
        # A misaligned load hides x13 until the address returns, then releases it.
        imm("addi", 13, 0, 19), imm("lw", 13, 0, 2), reg("sub", 14, 13, 0),
        store(14, 0, 3), imm("addi", 14, 14, -19),
        branch("bne", 14, 0, 2), branch("beq", 14, 0, 2),
        jal(14, 2), imm("jalr", 14, 0, 3),
        # Illegal shift, MUL, byte accesses, branch, JALR, FENCE, ECALL, unknown.
        0x02009713, 0x02208733, 0x00000703, 0x00e00023, 0x00002063,
        0x00001767, 0x0000000f, 0x00000073, 0xffffffff,
        # Older stores and sums survive EX redirects. Both younger slots must die.
        store(13, 0, 16), imm("addi", 15, 0, -5), branch("beq", 0, 0, 12),
        store(0, 0, 16), imm("addi", 15, 0, 20), imm("lw", 16, 0, 16),
        reg("add", 17, 16, 15), imm("addi", 18, 0, 7),
        imm("addi", 18, 18, -1), branch("bne", 18, 0, -4),
        jal(19, 12), store(0, 0, 4), imm("lw", 19, 0, 4),
        imm("addi", 20, 19, 29), imm("jalr", 21, 20, -4),
        store(0, 0, 0), store(0, 0, 4), reg("sub", 22, 21, 19),
        0xfffffb97, imm("addi", 24, 23, -2048), reg("sra", 25, 24, 11),
    ]
    return words


def mixed():
    rng = Random(SEED + 1)
    words = [imm("addi", 31, 0, 1024)]
    for _ in range(4096):
        # Favor repeated writes and short RAW distances without starving x0.
        rd, a, b = (rng.randrange(9) for _ in range(3))
        op = rng.randrange(16)
        if op < 6:
            name = rng.choice("add add sub sll slt sltu xor srl sra or and".split())
            words.append(reg(name, rd, a, b))
        elif op < 10:
            name = rng.choice("addi addi slti sltiu xori ori andi".split())
            words.append(imm(name, rd, a, rng.randrange(-2048, 2048)))
        elif op == 10:
            words.append(imm(rng.choice(("slli", "srli", "srai")), rd, a, rng.randrange(32)))
        elif op < 14:
            offset = rng.randrange(32) * 4 - 1024
            words.append(store(b, 31, offset) if op == 11 else imm("lw", rd, 31, offset))
        elif op == 14:
            kind = rng.choice(("beq", "bne", "blt", "bge", "bltu", "bgeu"))
            words.extend((branch(kind, a, b, 12), store(b, 0, 12), imm("addi", rd, a, -1)))
        else:
            words.append(rng.getrandbits(20) << 12 | rd << 7 | rng.choice((0x17, 0x37)))
    return words


def original(name, end_pc):
    """Use only the instruction words from the original bench's put calls."""
    code = (HERE / "rv32_tb.sv").read_text().split(f"task automatic {name}_program;")[1]
    rows = re.findall(r"put\(\s*(\d+),\s*32'h([0-9a-fA-F]+),", code.split("endtask")[0])
    words = {int(pc): int(word, 16) for pc, word in rows}
    return [words[pc] for pc in range(0, end_pc + 1, 4)]


def shadow_hazards():
    """Move the older write and the reader independently across the MEM and WB edges."""
    producers = [imm("ori", 1, 0, 64), imm("addi", 1, 0, 128), imm("lw", 1, 0, 4)]
    consumers = [
        [reg("add", 5, 1, 1)],
        [imm("lw", 2, 0, 8), reg("sub", 5, 1, 2)],
        [imm("lw", 2, 0, 8), reg("sub", 5, 2, 1)],
        [imm("lw", 1, 0, 3), reg("xor", 5, 1, 0)],
        [store(1, 0, 32), imm("lw", 5, 0, 32)],
        [imm("xori", 1, 0, -3), reg("add", 5, 1, 0)],
        [branch("bne", 1, 0, 12), store(0, 0, 4), imm("lw", 1, 0, 0)],
        [imm("addi", 1, 0, 128), imm("lw", 5, 1, -124)],
    ]
    filler = imm("ori", 0, 0, 0)
    bad_load = imm("lw", 1, 0, 2)
    words = []
    for producer in producers:
        for before in range(6):
            for after in range(6):
                for consumer in consumers:
                    words += [producer] + [filler] * before + [bad_load] + [filler] * after
                    words.extend(consumer)
    return words


def compile_kernel(source, entry, *options):
    flags = ["--target=riscv32-unknown-elf", "-march=rv32i", "-mabi=ilp32", "-O2",
             "-fno-unroll-loops", "-ffreestanding", "-nostdlib", "-fuse-ld=lld",
             f"-Wl,-Ttext=0,--image-base=0,--entry={entry},--oformat=binary"]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "kernel.bin"
        subprocess.run(["clang", *flags, *options, HERE / source, "-o", path], check=True)
        body = [word for word, in struct.iter_unpack("<I", path.read_bytes())]
    # Call the leaf function at PC 8. Its return lands on the jump past the image.
    return [jal(1, 8), jal(0, 4 * (len(body) + 1)), *body]


def dot(rd, a, b):
    return (b << 20) | (a << 15) | (rd << 7) | 0x0b


def dot_directed():
    words = [
        imm("xori", 1, 0, -1), imm("ori", 2, 0, 8),
        # Both operands wait for a pending DOT instead of taking an older ready result.
        imm("ori", 3, 0, 7), dot(3, 1, 1), dot(4, 3, 3),
        # The newest scalar writer can also hide a pending DOT.
        dot(5, 1, 1), imm("ori", 5, 0, 4), dot(6, 5, 2),
        dot(7, 1, 1), dot(7, 2, 2), reg("sub", 8, 7, 6),
        dot(9, 1, 2), store(9, 0, 8), imm("lw", 10, 0, 8), dot(11, 10, 7),
        dot(12, 2, 2), store(1, 12, 0), imm("lw", 13, 12, 0),
        reg("add", 14, 13, 2), dot(15, 14, 2), imm("addi", 16, 15, -2048),
        dot(0, 1, 1), dot(17, 0, 1), dot(18, 1, 1), imm("lw", 18, 0, 2),
        imm("lw", 19, 0, 4), dot(20, 18, 19),
        # Both cores take the branch. The standard core faults on DOT and keeps x21.
        imm("ori", 21, 0, 64), imm("ori", 22, 0, 64), dot(21, 2, 2),
        branch("beq", 21, 22, 12), dot(21, 1, 1), store(21, 0, 8),
        dot(23, 21, 22), dot(24, 23, 1), dot(24, 1, 24),
    ]
    # Exercise every reserved funct3 and funct7 value separately.
    words += [dot(24, 24, 24) | (f << 12) for f in range(1, 8)]
    words += [dot(24, 24, 24) | (f << 25) for f in range(1, 128)]
    return words + [dot(25, 24, 1)]


def dot_burst():
    rng = Random(SEED + 2)
    words = [imm("lw", i, 0, 4*i) for i in range(16, 30)]
    words += [imm("xori", 30, 0, -1), imm("ori", 31, 0, 0)]
    words += [dot(1, 30, 30), dot(2, 31, 30), dot(3, 30, 31), dot(4, 30, 30)]
    for i in range(4, 4096):
        words.append(dot(i % 16, rng.randrange(16, 32), rng.randrange(16, 32)))
    return words


def dot_kernel():
    # x31 walks two parallel arrays at byte offsets 64 and 512.
    words = [imm("addi", 31, 0, 64), imm("addi", 30, 0, 448)]
    loop = len(words)
    for i in range(4):
        words += [imm("lw", 1+i, 31, 4*i), imm("lw", 5+i, 31, 448+4*i)]
    words += [dot(9+i, 1+i, 5+i) for i in range(4)]
    words += [reg("add", 13+i, 13+i, 9+i) for i in range(4)]
    words.append(imm("addi", 31, 31, 16))
    words.append(branch("bne", 31, 30, 4*(loop - len(words))))
    return words + [reg("add", 1, 13, 14), reg("add", 2, 15, 16),
                    reg("add", 3, 1, 2), store(3, 0, 4)]


def programs(extended=False, dot8=False):
    suite = {
        "original": original("original", 240),
        "shifts": original("shift", 84),
        "independent": independent(),
        "directed": directed(),
        "dependency": [imm("addi", 1, 1, n - 128) for n in range(256)],
        "mixed": mixed(),
        "sum": compile_kernel("rv32_surf_checksum.c", "checksum"),
        "sum4": compile_kernel("rv32_surf_checksum.c", "checksum", "-DUNROLL"),
    }
    if extended:
        suite["shadow"] = shadow_hazards()
    if dot8:
        suite.update(dot_directed=dot_directed(), dot_burst=dot_burst(), dot_kernel=dot_kernel())
        suite["dot_c"] = compile_kernel("rv32_surf_dot8.c", "dot_kernel")
        suite["dot_scalar_c"] = compile_kernel("rv32_surf_dot8.c", "dot_kernel", "-DSCALAR")
    return suite
