module top(output int combined_width);
    assign combined_width = a_pkg::PEER_WIDTH + b_pkg::PEER_WIDTH;
endmodule
