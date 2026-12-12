// Hold a compositor lock only on the disposable nested Wayland socket.
// The acceptance runner closes the entire session after these checks.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wayland-client.h>
#include "lock-protocol.h"

static void announce(void *data, struct ext_session_lock_v1 *lock) {
    puts("locked");
    fflush(stdout);
}

static void finished(void *data, struct ext_session_lock_v1 *lock) { exit(2); }
static const struct ext_session_lock_v1_listener listener = {announce, finished};

static void bind_global(void *data, struct wl_registry *registry, uint32_t id, const char *name, uint32_t version) {
    if (!strcmp(name, ext_session_lock_manager_v1_interface.name)) {
        struct ext_session_lock_manager_v1 *manager =
            wl_registry_bind(registry, id, &ext_session_lock_manager_v1_interface, 1);
        ext_session_lock_v1_add_listener(ext_session_lock_manager_v1_lock(manager), &listener, NULL);
    }
}
static void remove_global(void *data, struct wl_registry *registry, uint32_t id) {}

int main(void) {
    const char *socket = getenv("SELVEDGE_TEST_SOCKET");
    if (!socket || strncmp(socket, "/tmp/selvedge-", strlen("/tmp/selvedge-"))) return 1;
    struct wl_display *display = wl_display_connect(socket);
    if (!display) return 1;
    struct wl_registry_listener registry = {bind_global, remove_global};
    wl_registry_add_listener(wl_display_get_registry(display), &registry, NULL);
    while (wl_display_dispatch(display) >= 0) {}
}
