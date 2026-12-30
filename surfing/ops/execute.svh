    // A valid instruction selects exactly one result graph. JAL and
    // JALR compute the link concurrently with the independent target.
    logic jump, branch, use_logic, jump_kill;
    logic logic_launch, logic_valid, result_valid;
    logic [4:0] logic_op;
    logic [31:0] logic_a, logic_b, logic_result, returned;
    logic branch_issue, branch_early, branch_wait, branch_decide;
    logic branch_taken, branch_fault;
    tag_t youngest;
    logic kill, redirect_pending, wait_jalr, ctrl_launch, ctrl_valid;
    logic ctrl_held, ctrl_jalr, ctrl_relative, ctrl_live;
    logic [1:0] ctrl_tags, low_target;
    logic [31:0] ctrl_base, ctrl_offset, ctrl_result, ctrl_saved;

    assign jump = ex.op == JAL || ex.op == JALR;
    assign branch = ex.op >= BEQ && ex.op <= BGEU;
    assign use_logic = branch || (ex.op >= SLL && ex.op <= LUI);

    assign logic_launch = issue && use_logic;
    assign logic_op = ex.op;
    assign logic_a = a;
    assign logic_b = ex.op == LUI ? ex.imm : b;
    rv32_surf_logic_exec #(.LATENCY(LATENCY)) operations (
        .clk, .reset, .launch(logic_launch), .op(logic_op),
        .a(logic_a), .b(logic_b), .valid(logic_valid), .result(logic_result)
    );

    assign surf_launch = issue && !use_logic && ex.op != BAD;
    assign surf_sub = ex.op == SUB;
    assign surf_a = ex.op == AUIPC || jump ? ex.instr.pc : a;
    assign surf_b = jump ? 32'd4 : ex.op == ADD || ex.op == SUB ? b : ex.imm;
    rv32_surf_exec #(.LATENCY(LATENCY)) arithmetic (
        .clk, .reset, .launch(surf_launch), .sub(surf_sub),
        .a(surf_a), .b(surf_b), .valid(surf_valid), .result(surf_result)
    );

    assign mem = tags[LATENCY];
    assign result_valid = mem.use_logic ? logic_valid : surf_valid;
    assign returned = mem.use_logic ? logic_result : surf_result;

    // A conditional branch holds the next instruction in ID until its
    // comparison returns. On a fall-through that ID instruction enters
    // EX on the decision edge, with fresh register and bypass sources.
    assign branch_issue = issue && branch;
    assign youngest = tags[0];
    assign branch_early = youngest.instr.valid && youngest.branch;
    assign branch_decide = !reset && mem.instr.valid && mem.branch;
    assign branch_wait = branch_early || branch_decide;
    assign branch_taken = branch_decide && logic_valid && logic_result[0];
    assign branch_fault = branch_taken && (target[1] || !(ctrl_live || ctrl_held));

    // A waiting branch needs the earlier target from decode. The only
    // EX target launch is an aligned JALR using the forwarded base.
    assign ctrl_relative = (decoded.op >= BEQ && decoded.op <= BGEU) || decoded.op == JAL;
    assign ctrl_jalr = jump_kill && ex.op == JALR;
    assign ctrl_launch = ctrl_jalr ||
        (!reset && !stall && !kill && !redirect_pending && !branch_issue &&
         !branch_early && id.valid && ctrl_relative);
    assign ctrl_base = ctrl_jalr ? a : id.pc;
    assign ctrl_offset = ctrl_jalr ? ex.imm : decoded.imm;
    rv32_surf_target control (
        .clk, .reset, .launch(ctrl_launch), .base(ctrl_base),
        .offset(ctrl_offset), .valid(ctrl_valid), .result(ctrl_result)
    );

    assign low_target = ex.op == JALR ? (a[1:0] + ex.imm[1:0]) & 2'b10 :
                                       ex.instr.pc[1:0] + ex.imm[1:0];
    assign ctrl_live = ctrl_tags[1] && ctrl_valid;
    assign target = (ctrl_live ? ctrl_result : ctrl_saved) & 32'hffff_fffe;
    assign jump_kill = issue && jump && low_target == 0;
    assign kill = jump_kill || (branch_taken && !branch_fault);
    assign redirect = (branch_taken && !branch_fault) ||
                      (!reset && redirect_pending && !wait_jalr && (ctrl_live || ctrl_held));

    always_comb begin
        issued = '0;
        issued.instr = ex.instr;
        issued.instr.valid = issue;
        issued.use_logic = use_logic;
        issued.branch = branch;
        issued.load = ex.op == LW;
        issued.store = ex.op == SW;
        issued.fault = ex.op == BAD || (jump && low_target != 0);
        issued.rd = issued.fault ? 0 : ex.rd;
    end

    assign mem_fault = mem.fault || !result_valid || branch_fault
                       || ((mem.load || mem.store) && surf_result[1:0] != 0);
