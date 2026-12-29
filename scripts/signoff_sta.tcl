# Replay the final OpenSTA scene in the same offline image as LibreLane.
set top tt_um_xioshark_wireforge
set run $::env(WF_RUN)
set corner $::env(WF_CORNER)
set scene [glob -directory $run *-openroad-stapostpnr/$corner]
if {[llength $scene] != 1} { error "Expected one post-route scene for $corner" }
set_cmd_units -time ns -capacitance pF -current mA -voltage V -resistance kOhm -distance um
define_corners $corner
set log [open $scene/sta.log]
set libs {}
while {[gets $log line] >= 0} {
    if {[regexp {^\+ read_liberty -corner (\S+) (\S+)$} $line -> name lib]} {
        if {$name ne $corner} { error "Mixed timing corners" }
        puts "Reading $lib"
        read_liberty -corner $corner $lib
        lappend libs $lib
    }
}
close $log
if {[llength $libs] != 4} { error "Missing stdcell, IO or SRAM libraries" }
read_verilog $run/final/nl/$top.nl.v
link_design $top
read_sdc $scene/resolved.sdc
read_spef $run/final/spef/nom/$top.nom.spef

set clk [get_clocks clk]
set pos [all_registers -rise_clock $clk]
set neg [all_registers -fall_clock $clk]
set uio [get_ports uio_in*]
set mem [get_pins {dmem/A_ADDR* dmem/A_DIN* dmem/A_BM* dmem/A_MEN dmem/A_WEN dmem/A_REN}]
puts "posedge [llength $pos], negedge [llength $neg], uio [llength $uio], dmem [llength $mem]"
if {[llength $neg] != 0 || [llength $pos] != [llength [all_registers]] ||
    [llength $uio] != 8 || [llength $mem] != 76} {
    error "Expected only rising-edge registers on clk, 8 UIO inputs and 76 DMEM inputs"
}

# Classify by the propagated source edge, even for DFFs behind inverters.
set fd [open registers.tsv w]
foreach edge {rise fall} {
    foreach pin [all_registers -${edge}_clock $clk -output_pins] {
        set nets [get_nets -quiet -of_objects $pin]
        if {[llength $nets] != 1} { continue }
        set name [get_full_name $pin]
        set q($name) [get_full_name $nets]
        puts $fd "$edge\t$name\t$q($name)"
    }
}
close $fd

# Intersect the combinational fan-in with Q pins (startpoints_only
# returns the clock pins of sequential cells in this OpenSTA build).
set miso [get_ports {uo_out[0]}]
set fd [open miso.tsv w]
set drivers {}
foreach pin [get_fanin -flat -to $miso] {
    set name [get_full_name $pin]
    if {[info exists q($name)]} {
        lappend drivers $name
        puts $fd "$name\t$q($name)"
    } elseif {[string match ui* $name] || $name in {rst_n ena clk}} {
        error "Primary input in MISO cone: $name"
    }
}
close $fd
set miso_q [lindex $drivers 0]
if {[llength $drivers] != 1 || $q($miso_q) ne "host.miso_q"} {
    error "Expected only host.miso_q in MISO cone, found $drivers"
}

# UIO can affect A_WEN only through capture. Use the shared logic from
# its first multi-source gate onward, excluding the input buffers that
# also feed the direct packed_pins data bits. No internal net names needed.
set reduction {}
foreach pin [get_fanin -flat -to [get_pins dmem/A_WEN]] {
    if {[get_property $pin direction] ne "output"} { continue }
    set sources [get_fanin -flat -startpoints_only -to $pin]
    if {[llength $sources] < 2} { continue }
    foreach src $sources {
        if {[string match uio_in* [get_full_name $src]]} {
            lappend reduction $pin
            break
        }
    }
}
if {![llength $reduction]} { error "Capture reduction not found" }

proc paths {label count args} {
    foreach delay {max min} {
        report_checks -path_delay $delay -sort_by_slack -group_path_count $count \
            -endpoint_path_count 1 -format full_clock_expanded -digits 6 \
            -fields {slew capacitance fanout input_pin net} -no_line_splits \
            {*}$args > $label.$delay.rpt
    }
}
paths global 10
paths rise_rise 5 -from $pos -to $pos
foreach im {imem0 imem1} {
    paths ${im}_dmem 5 -from [get_pins $im/A_DOUT*] -to $mem
}
paths miso_q 1 -from [get_pins $miso_q] -to $miso
paths uio_all 5 -from $uio
paths uio_dmem 5 -from $uio -to $mem
paths uio_cap 5 -from $uio -through $reduction -to $mem
foreach port $uio {
    regexp {\[([0-7])\]} [get_full_name $port] -> bit
    paths uio_cap_$bit 1 -from $port -through $reduction -to $mem
}

# Sensitivity only. Leave the routed SDC and all nominal reports untouched.
set_input_delay -clock $clk -min 0 $uio
foreach {label filters} [list uio_cap [list -through $reduction -to $mem] uio_dmem [list -to $mem] uio_all {}] {
    report_checks -path_delay min -from $uio {*}$filters -sort_by_slack \
        -format full_clock_expanded -digits 6 -fields {net input_pin} \
        -no_line_splits > $label.zero_min.rpt
}
