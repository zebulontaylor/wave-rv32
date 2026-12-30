// Check every isolated window from arbitrary storage. The write-data latch
// feeds the RF during the same window. Two updates must reach a fixed point.
module settle (
    input wire [`STATE_WIDTH-1:0] initial_state,
    input wire reset, stall, imem_valid, dmem_ready,
    input wire [3:0] window_id,
    input wire [31:0] imem_rdata, dmem_rdata,
    input wire [133:0] primary_port_one, primary_port_zero,
    input wire [31:0] wb_port_one, wb_port_zero,
    output wire stable, gates, cleared, quiet, ok
);
    wire [`STATE_WIDTH-1:0] state [0:3];
    wire [30:0] open_row [0:2];
    wire [2:0] action, commit, read, write, fetch, jump, launch, back;
    assign state[0] = initial_state;
    for (genvar j = 0; j < 3; j++) begin : evaluate
        // Do not apply a second PC edge to check an already closed window.
        wire [3:0] window = j != 0 && window_id == 10 ? 0 : window_id;
        phase local_window (
            .phase_q(state[j]), .following(state[j+1]), .rf_open(open_row[j]),
            .reset, .window, .stall, .imem_valid, .dmem_ready, .imem_rdata, .dmem_rdata,
            .primary_port_one, .primary_port_zero, .wb_port_one, .wb_port_zero,
            .issue(fetch[j]), .commit_valid(commit[j]), .redirect(jump[j]),
            .dmem_read(read[j]), .dmem_write(write[j]), .mem_valid(action[j]),
            .primary_port_launch(launch[j]), .wb_port_launch(back[j])
        );
    end

`ifdef PC_BOARD
    wire writing = window_id == 8;
    wire [30:0] selected = initial_state[1481] ? initial_state[1345 +: 31] : initial_state[1211 +: 31];
    wire reset_state = state[1][1487:1481] == 0 && state[1][1056:30] == 0;
`else
    wire writing = window_id == 8 || window_id == 9;
    wire [30:0] selected = initial_state[1084 +: 31];
    wire reset_state = state[1][1222:1220] == 0 && state[1][1021:30] == 0;
`endif
    wire [30:0] expected_open = reset ? 31'h7fffffff :
        (writing && initial_state[`STATE_WIDTH-1]) ? selected : 0;
    assign stable = state[2] == state[3] && (writing || state[1] == state[2]) &&
        (window_id != 0 || reset || state[1] == state[0]);
    assign gates = open_row[0] == expected_open && open_row[1] == expected_open &&
        open_row[2] == expected_open;
    assign cleared = !reset || (reset_state &&
        state[1][29:0] == (window_id == 10 ? 30'd0 : initial_state[29:0]));
    assign quiet = !reset || !(|{action, commit, read, write, fetch, jump, launch, back});
    assign ok = stable && gates && cleared && quiet;
endmodule
