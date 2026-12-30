    // During EX an arithmetic result is pending. By the following
    // burst cycle only a load still needs to block new readers.
    // An accepted younger writer replaces that status. Jumps cannot
    // replace it here because a misaligned link leaves the old value.
    logic [31:0] waiting;
    wire [31:0] admit = take && !redirect && decoded.pairable ? 32'd1 << decoded.rd : 0;
    wire [31:0] admit2 = take2 && !redirect ? 32'd1 << decoded2.rd : 0;
    wire [31:0] current = 32'd1 << issued.rd;
    wire [31:0] current2 = 32'd1 << issued2.rd;
    wire [31:0] late_load = issued2.load ? current2 : issued.load ? current & ~current2 : 0;
    always_ff @(posedge clk) begin
        if (reset) waiting <= 0;
        else waiting <= 32'hffff_fffe & ((decoded2.surf ? admit2 : 0) |
                        (decoded.surf ? admit & ~admit2 : 0) |
                        (late_load & ~(admit | admit2)));
    end
