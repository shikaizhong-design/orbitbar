.PHONY: build test install uninstall clean

ARCH ?= $(shell uname -m)
BUILD_DIR := .build
DYLIB := $(BUILD_DIR)/OrbitBar.dylib
TEST_BIN := $(BUILD_DIR)/orbitbar-tests

build:
	@mkdir -p $(BUILD_DIR)
	clang -arch $(ARCH) -mmacosx-version-min=14.0 -O2 -c Sources/orbitbar_init.c -o $(BUILD_DIR)/orbitbar_init.o
	swiftc -emit-library -O \
		-target $(ARCH)-apple-macosx14.0 \
		-Xlinker -install_name -Xlinker @rpath/OrbitBar.dylib \
		Sources/OrbitBar.swift $(BUILD_DIR)/orbitbar_init.o \
		-o $(DYLIB)
	@rm -f $(BUILD_DIR)/orbitbar_init.o
	@ls -lh $(DYLIB)

test:
	@mkdir -p $(BUILD_DIR)
	swiftc -parse-as-library -DPREVIEW_PNG -target $(ARCH)-apple-macosx14.0 \
		Sources/OrbitBar.swift Tests/OrbitBarTests.swift -o $(TEST_BIN)
	@$(TEST_BIN)
	@python3 -m unittest discover -s Tests -v
	@for f in Scripts/install.sh Scripts/uninstall.sh; do bash -n "$$f" || exit 1; done

install:
	@chmod +x Scripts/install.sh Scripts/uninstall.sh Scripts/patch_macho.py
	@./Scripts/install.sh

uninstall:
	@chmod +x Scripts/uninstall.sh
	@./Scripts/uninstall.sh

clean:
	@rm -rf $(BUILD_DIR)
