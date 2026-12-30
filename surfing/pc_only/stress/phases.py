"""Directed offer and completion schedules for the PC-only CPU bench."""

from rv32_surf import execute
from rv32_surf_programs import branch, imm, jal, reg, store


# Move both inputs across send and receive. The decision sees the final
# values by 29 ns even when their transitions occur in opposite order.
CHANGES_PS = (4500, 4999, 5001, 6399, 6401, 11699, 11701, 12399, 12401, 20000, 28999, 29000)


def _cycles(rom):
    trace = []

    def drive(valid, offer_stall, retire_stall, ready):
        k = len(trace) % len(CHANGES_PS)
        trace.append((valid, offer_stall, retire_stall, ready, CHANGES_PS[k], CHANGES_PS[-1-k]))

    for index, op in enumerate(execute(rom)):
        # No issue when the instruction is absent or the offer is blocked,
        # even if the slot becomes available before the decision.
        if index % 3 == 0:
            drive(0, 0, 0, 1)
        if index % 3 == 1:
            drive(1, 1, 0, 1)

        # Keep the same instruction outstanding through every failed
        # decision. Repeated valid offers must never launch another copy.
        waits = (1, 3, 2, 8, 4, 17, 5)[index % 7]
        for attempt in range(waits):
            valid = int(attempt % 4 != 2)
            busy = int(attempt % 4 == 3)
            if op.request:
                # Withhold the grant, stall a granted transfer, then do both.
                stall, ready = ((0, 0), (1, 1), (1, 0))[attempt % 3]
            else:
                stall, ready = 1, attempt % 2
            drive(valid, busy, stall, ready)
        # A held response can retire with no new instruction or with a
        # blocked offer. Non-memory instructions must ignore readiness.
        drive(index % 2, index % 2, 0, int(op.request is not None))

    return trace


def stress():
    """Yield (name, instruction words, cycle tuples) for the CAE program driver."""
    self_write = [
        imm("addi", 1, 0, 1), imm("addi", 1, 1, 7), reg("add", 1, 1, 1),
        imm("xori", 1, 1, -1), imm("addi", 1, 1, 1), imm("srai", 1, 1, 1),
        reg("sub", 31, 0, 1), reg("add", 31, 31, 31), imm("addi", 0, 31, 1),
        store(31, 0, 16), imm("lw", 31, 0, 16), reg("add", 1, 31, 1),
    ]
    # Each trip decreases x2 by one and writes two different words to
    # address 128. Losing or replaying an update changes the load sequence.
    same_address = [
        imm("addi", 1, 0, 128), imm("addi", 2, 0, 5),
        store(2, 1, 0), imm("lw", 3, 1, 0), imm("addi", 3, 3, 7),
        store(3, 1, 0), imm("lw", 2, 1, 0), imm("addi", 2, 2, -8),
        branch("bne", 2, 0, -24), store(1, 1, 0), imm("lw", 1, 1, 0),
        imm("lw", 0, 1, 0), store(0, 1, 0), imm("lw", 4, 1, 0),
    ]
    # JALR reads its own destination. Its target uses the old x4 = 37,
    # while the next instruction needs the link x4 = 32.
    redirects = [
        imm("addi", 1, 0, 9), imm("addi", 1, 1, -1),
        branch("bne", 1, 0, 8), store(0, 0, 128),
        jal(3, 8), store(0, 0, 128),
        imm("addi", 4, 0, 37), imm("jalr", 4, 4, 0), store(0, 0, 128),
        reg("sub", 5, 4, 3), branch("bne", 5, 5, 8), imm("addi", 5, 5, 1),
        store(5, 0, 128), imm("lw", 6, 0, 128),
    ]
    faults = [
        imm("addi", 1, 0, 37), imm("lw", 1, 0, 2), store(1, 0, 2),
        branch("beq", 0, 0, 2), branch("bne", 0, 0, 2),
        jal(1, 2), imm("jalr", 1, 0, 3), 0x022080b3, 0xffffffff,
        imm("addi", 1, 1, 1), store(1, 0, 4), imm("lw", 1, 0, 4),
    ]
    for name, rom in (("self_write", self_write), ("same_address", same_address),
                      ("redirects", redirects), ("faults", faults)):
        yield "stress_" + name, rom, _cycles(rom)
