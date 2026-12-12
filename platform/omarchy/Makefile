CXXFLAGS ?= -O2
TARGET := ../../target/selvedge-input.so

.PHONY: all server input

all: server input

# Use the bindings shipped with the locked whisper-rs-sys release on Linux.
server:
	cd ../.. && WHISPER_DONT_GENERATE_BINDINGS=1 cargo build --release --locked

# Always compile against the installed compositor headers. Replacing a
# loaded plugin in place could otherwise invalidate the running compositor.
input:
	mkdir -p $(dir $(TARGET))
	$(CXX) $(CXXFLAGS) -std=c++23 -shared -fPIC -fno-gnu-unique -Wall -Wextra \
		$$(pkg-config --cflags hyprland) input.cpp -o $(TARGET).new
	mv $(TARGET).new $(TARGET)
