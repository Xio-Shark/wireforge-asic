# Makefile
# See https://docs.cocotb.org/en/stable/quickstart.html for more info

# defaults
SIM ?= icarus
FST ?= -fst # Use more efficient FST format
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(CURDIR)/../src
PROJECT_SOURCES = project.v wf_core.v wf_fifo.v wf_host_spi.v wf_crc.v wf_dmem_cap.v sram_bb.v
export PYTEST_DISABLE_PLUGIN_AUTOLOAD ?= 1
export PYTHONDONTWRITEBYTECODE = 1
export PYTHONPATH := $(abspath $(CURDIR)/..):$(PYTHONPATH)
CUSTOM_COMPILE_DEPS += $(CURDIR)/Makefile

# Behavioural model of the IHP SRAM macro (RTL and gate level simulation).
# SIM also skips the macro's blackbox declaration in src/sram_bb.v.
SRAM_MODEL = $(CURDIR)/sram_model/RM_IHPSG13_1P_512x16_c2_bm_bist.v \
             $(CURDIR)/sram_model/RM_IHPSG13_1P_512x32_c2_bm_bist.v \
             $(CURDIR)/sram_model/RM_IHPSG13_1P_core_behavioral_bm_bist.v
VERILOG_SOURCES += $(SRAM_MODEL)
COMPILE_ARGS += -DFUNCTIONAL -DSIM

ifneq ($(GATES),yes)

# RTL simulation:
ifeq ($(SIM),icarus)
COMPILE_ARGS += -g2005
endif
ifeq ($(SIM),verilator)
COMPILE_ARGS += --timing
endif
PROBES ?= 1
ifeq ($(PROBES),0)
COMPILE_ARGS += -DGL_TEST
endif
SIM_BUILD = sim_build/rtl-$(SIM)-probes$(PROBES)
VERILOG_SOURCES += $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))

else

# Gate level simulation:
SIM_BUILD				= sim_build/gl
COMPILE_ARGS    += -DGL_TEST
# Cell models for the PDK in $(PDK) (ihp-sg13cmos5l or ihp-sg13g2), e.g. sg13cmos5l_stdcell.v
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
# Newer PDK versions ship the UDP (user-defined primitive) models in a separate file
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(CURDIR)/gate_level_netlist.v

endif

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR)

# Include the testbench sources:
VERILOG_SOURCES += $(CURDIR)/tb.v
TOPLEVEL = tb

# List test modules to run, separated by commas and without the .py suffix:
COCOTB_TEST_MODULES = test,test_protocols
CUSTOM_SIM_DEPS += $(wildcard test*.py ../tools/asm.py ../tools/golden.py ../programs/*.asm)

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim
