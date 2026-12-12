// A headless seat needs a keyboard layout and a pointer for GTK to bind
// wl_keyboard and wl_pointer. No events are injected through these devices.
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include <wayland-client.h>
#include <xkbcommon/xkbcommon.h>

static const struct wl_message keymap[] = {{"keymap", "uhu", NULL}};
static const struct wl_interface keyboard = {"zwp_virtual_keyboard_v1", 1, 1, keymap, 0, NULL};
static const struct wl_interface pointer = {"zwlr_virtual_pointer_v1", 1, 0, NULL, 0, NULL};
static const struct wl_interface *keyboard_args[] = {&wl_seat_interface, &keyboard};
static const struct wl_interface *pointer_args[] = {&wl_seat_interface, &pointer};
static const struct wl_message add_keyboard[] = {{"create_virtual_keyboard", "on", keyboard_args}};
static const struct wl_message add_pointer[] = {{"create_virtual_pointer", "?on", pointer_args}};
static const struct wl_interface managers[] = {
    {"zwp_virtual_keyboard_manager_v1", 1, 1, add_keyboard, 0, NULL},
    {"zwlr_virtual_pointer_manager_v1", 1, 1, add_pointer, 0, NULL},
};
static struct wl_proxy *devices[2], *seat;

static void bind_global(void *data, struct wl_registry *registry, uint32_t id, const char *name, uint32_t version) {
    for (int i = 0; i < 2; ++i)
        if (!strcmp(name, managers[i].name))
            devices[i] = wl_registry_bind(registry, id, &managers[i], 1);
    if (!strcmp(name, "wl_seat"))
        seat = wl_registry_bind(registry, id, &wl_seat_interface, 1);
}

static void remove_global(void *data, struct wl_registry *registry, uint32_t id) {}

int main(void) {
    // Only connect to the isolated socket passed by omarchy_acceptance.py.
    const char *socket = getenv("SELVEDGE_TEST_SOCKET");
    if (!socket || socket[0] != '/') return 1;
    struct wl_display *display = wl_display_connect(socket);
    if (!display) return 1;
    struct wl_registry_listener listener = {bind_global, remove_global};
    wl_registry_add_listener(wl_display_get_registry(display), &listener, NULL);
    if (wl_display_roundtrip(display) < 0 || !devices[0] || !devices[1] || !seat) return 1;
    struct wl_proxy *kbd = wl_proxy_marshal_flags(devices[0], 0, &keyboard, 1, 0, seat, NULL);
    wl_proxy_marshal_flags(devices[1], 0, &pointer, 1, 0, seat, NULL);
    struct xkb_context *ctx = xkb_context_new(0);
    struct xkb_keymap *keys = xkb_keymap_new_from_names(ctx, NULL, 0);
    char *map = xkb_keymap_get_as_string(keys, XKB_KEYMAP_FORMAT_TEXT_V1);
    int fd = memfd_create("test", 0);
    int size = strlen(map) + 1;
    if (write(fd, map, size) != size || lseek(fd, 0, SEEK_SET) < 0) return 1;
    wl_proxy_marshal_flags(kbd, 0, NULL, 1, 0, 1, fd, size);
    close(fd);
    if (wl_display_roundtrip(display) < 0) return 1;
    puts("ready");
    fflush(stdout);
    while (wl_display_dispatch(display) >= 0) {}
}
