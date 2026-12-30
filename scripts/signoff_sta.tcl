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

# Traverse all combinational fanout, including disabled arcs. A ranked STA
# report alone could miss a second, unconstrained endpoint.
proc sole_d {source} {
    set ends [get_fanout -flat -from $source -endpoints_only -trace_arcs all]
    if {[llength $ends] != 1 || ![regexp {^(.+)/D$} [get_full_name [lindex $ends 0]] -> inst]} {
        error "Unexpected endpoints for [get_full_name $source]: [llength $ends]"
    }
    return $inst
}
set pads [get_ports {ui_in* uio_in*}]
if {[llength $pads] != 16} { error "Missing input bits" }
set fd [open cdc.tsv w]
foreach port $pads {
    set name [get_full_name $port]
    if {![regexp {^(uio?)_in\[([0-7])\]$} $name -> bus bit]} { error $name }
    set key ${bus}_$bit
    set a [sole_d $port]
    set b [sole_d [get_pins $a/Q]]
    set prefix [expr {$bus eq "ui" ? "host." : "uio_"}]
    if {$q($a/Q) ne [format {%ssync1_q[%d]} $prefix $bit]} { error "Wrong first stage $name $q($a/Q)" }
    puts $fd "$name\t$a/D\t$q($a/Q)\t$b/D\t$q($b/Q)"
    paths pad_$key 1 -from $port
    paths settle_$key 1 -from [get_pins $a/Q] -to [get_pins $b/D]
}
close $fd
paths forbidden_dmem 1 -from $pads -to $mem

# Sensitivity only. Recompute every endpoint after changing min delay.
set_input_delay -clock $clk -min 0 $pads
foreach port $pads {
    regexp {^(uio?)_in\[([0-7])\]$} [get_full_name $port] -> bus bit
    sole_d $port
    report_checks -path_delay min -from $port -sort_by_slack \
        -format full_clock_expanded -digits 6 -fields {net input_pin} \
        -no_line_splits > pad_${bus}_$bit.zero_min.rpt
}
report_checks -path_delay min -from $pads -to $mem > forbidden_dmem.zero_min.rpt
