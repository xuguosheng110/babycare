PREFIX ?= /opt/rdk-lcd35f
CC ?= gcc
CFLAGS ?= -Wall -Wextra -O2

BUILD_DIR ?= build
BIN_LCD := $(BUILD_DIR)/rdk-lcd35f
BIN_TOUCH := $(BUILD_DIR)/rdk-touch35f
BIN_TEST := $(BUILD_DIR)/test-touch

.PHONY: all check clean install uninstall

all: $(BIN_LCD) $(BIN_TOUCH)

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

$(BIN_LCD): src/rdk-lcd35f.c | $(BUILD_DIR)
	$(CC) $(CFLAGS) -o $@ $< $$(pkg-config --cflags --libs libgpiod pixman-1 x11) -l:libXdamage.so.1 -l:libXfixes.so.3

$(BIN_TOUCH): src/rdk-touch35f.c | $(BUILD_DIR)
	$(CC) $(CFLAGS) -o $@ $< -lX11 -l:libXtst.so.6

$(BIN_TEST): tests/test-touch.c src/rdk-touch35f.c | $(BUILD_DIR)
	$(CC) $(CFLAGS) -Isrc -o $@ $< -lX11 -l:libXtst.so.6

check: $(BIN_TEST)
	$(abspath $(BIN_TEST))

install: all
	install -d "$(DESTDIR)$(PREFIX)" "$(DESTDIR)/etc/systemd/system" "$(DESTDIR)/usr/local/bin"
	install -m 0755 $(BIN_LCD) "$(DESTDIR)$(PREFIX)/rdk-lcd35f"
	install -m 0755 $(BIN_TOUCH) "$(DESTDIR)$(PREFIX)/rdk-touch35f"
	install -m 0755 scripts/rdk-screen35f "$(DESTDIR)$(PREFIX)/rdk-screen35f"
	install -m 0755 scripts/status.sh "$(DESTDIR)$(PREFIX)/rdk-lcd35f-status"
	install -m 0755 scripts/xfce-touch-tune.sh "$(DESTDIR)$(PREFIX)/xfce-touch-tune.sh"
	install -m 0644 README.md VERSION "$(DESTDIR)$(PREFIX)/"
	install -m 0644 config/rdk-lcd35f.env.example "$(DESTDIR)$(PREFIX)/rdk-lcd35f.env.example"
	install -m 0644 systemd/rdk-lcd35f.service "$(DESTDIR)/etc/systemd/system/rdk-lcd35f.service"
	install -m 0644 systemd/rdk-touch35f.service "$(DESTDIR)/etc/systemd/system/rdk-touch35f.service"
	ln -sf "$(PREFIX)/rdk-screen35f" "$(DESTDIR)/usr/local/bin/rdk-screen35f"
	ln -sf "$(PREFIX)/rdk-lcd35f-status" "$(DESTDIR)/usr/local/bin/rdk-lcd35f-status"

uninstall:
	rm -f "$(DESTDIR)/usr/local/bin/rdk-screen35f" "$(DESTDIR)/usr/local/bin/rdk-lcd35f-status"
	rm -f "$(DESTDIR)/etc/systemd/system/rdk-lcd35f.service" "$(DESTDIR)/etc/systemd/system/rdk-touch35f.service"
	rm -rf "$(DESTDIR)$(PREFIX)"

clean:
	rm -rf $(BUILD_DIR) rdk-lcd35f rdk-touch35f test-touch
