// Probe the settled values at the TT map's timing arcs. Tag bits 9:5
// select logic, branch, load, store and fault. Bits 4:0 hold rd.
wire [74:0] first_tag = \bypass[0].slot ;
wire [74:0] mem_tag = \bypass[1].slot ;

function automatic tag_ok(input [74:0] tag);
    tag_ok = !tag[74] ||
             ((!(tag[8] || tag[6]) || tag[4:0] == 0) &&
              (!(tag[7] || tag[6]) || !tag[9]) &&
              (!tag[8] || !ex[116]));
endfunction

// SW and the six conditional branches occupy opcodes 14 through 20.
wire ex_ok = !ex[116] || ex[51:47] < 14 || ex[51:47] > 20 || ex[36:32] == 0;
wire invariant = ex_ok && tag_ok(first_tag) && tag_ok(mem_tag) &&
                 (!(first_tag[74] && first_tag[8]) || !\control.adder.pending [0]) &&
                 (!(mem_tag[74] && mem_tag[8]) || !\control.adder.valid );

// _7186_ needs both _2314_ and _1128_ high to pass a target change.
// _7190_ needs at least one of rd[3:2] high to propagate it further.
wire branch_blocked = !(_2314_ && _1128_) || (!_2311_ && mem_tag[3:2] == 0 && _2319_);

// _7187_ needs load or store. _7190_ needs a valid MEM tag. With
// these enables, _8652_ NANDs a bypass select against returned bit 0.
wire address_blocked = !(mem_tag[74] && (mem_tag[7] || mem_tag[6])) || _2756_;

// From MEM insn[20] through the x16/x17 mux and the WB override.
wire [9:0] store_path = {mem_tag[30], _6092_, _6093_, _6721_, _6760_,
                         _6822_, _6828_, _6829_, _6839_, dmem_wdata[4]};
wire store_open = \regs[16] [4] && !\regs[17] [4] && !_6762_ &&
                  !_6815_ && (_6825_ || _6827_) && _6814_ &&
                  !_6699_ && _6838_ && !_6685_ && _6840_;
wire tx_next = \control.adder.launch_d [33];
wire bypass_nand = _2756_;

// A fault can release the older WB value through _8657_. These nets
// follow the rising capture[0] path, distinct from the arc via _8652_.
wire [14:0] load_path = {\arithmetic.captured [0], dmem_addr[0], _2316_,
                         _2317_, _2319_, _2760_, _2761_, _2764_, _2765_,
                         _6605_, _2157_, _2158_, _2234_,
                         \control.adder.word [33], tx_next};
wire load_open = !dmem_addr[1] && mem_tag[7] && !mem_tag[5] && !_2309_ &&
                 (|mem_tag[3:2]) && _2315_ && _2310_ &&
                 _2318_ && _2320_ && !_2322_ && !_2321_ && !_2752_ &&
                 _2350_ && !(_2762_ && _2323_) && !(_2763_ && \src_a.snapshot [1]) &&
                 _2750_ && !_2759_ && _2749_ && !_2769_ &&
                 !_2772_ && !_6625_ && !_2770_ && _2233_ && !_2232_;
