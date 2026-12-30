    // Substitute the proven full-cycle interface of the shared DOT4.
    // The two combinational references receive the actual output pins
    // of the controller, including their operand order and lane packing.
    wire [31:0] low_products, high_products;
    wire [9:0] low_sum, high_sum;
    dot4_products low_lanes (.a(dot_a[15:0]), .b(dot_b[15:0]), .products(low_products));
    dot4_products high_lanes (.a(dot_a[31:16]), .b(dot_b[31:16]), .products(high_products));
    dot4_reduce low (.products(low_products), .sum(low_sum));
    dot4_reduce high (.products(high_products), .sum(high_sum));
    logic pending;
    logic [9:0] pending_lo, pending_hi;
    always_ff @(posedge clk) begin
        pending <= !dot_reset && dot_launch;
        pending_lo <= low_sum;
        pending_hi <= high_sum;
        dot_valid <= !dot_reset && pending;
        dot_lo <= !dot_reset && pending ? pending_lo : 0;
        dot_hi <= !dot_reset && pending ? pending_hi : 0;
    end

    function automatic [31:0] dot_word(input logic [31:0] x, y);
        logic [31:0] pair [0:3];
        for (int i = 0; i < 4; i++)
            pair[i] = x[8*i +: 4] * y[8*i +: 4] +
                      x[8*i+4 +: 4] * y[8*i+4 +: 4];
        dot_word = (pair[0] + pair[1]) + (pair[2] + pair[3]);
    endfunction

    // Three rising edges separate issue from observing WB. Start from
    // arbitrary state so the neighboring issues can also be DOT8.
    wb_t launch, waiting, expected;
    always_ff @(posedge clk) begin
        launch.valid <= !reset && dot_launch;
        launch.pc <= s.ex.instr.pc;
        launch.insn <= s.ex.instr.insn;
        launch.fault <= 0;
        launch.rd <= s.ex.rd;
        launch.data <= dot_word(dot_a, dot_b);
        waiting <= reset ? '0 : launch;
        expected <= reset ? '0 : waiting;
    end
    assign exact = !expected.valid || expected == s.wb;
