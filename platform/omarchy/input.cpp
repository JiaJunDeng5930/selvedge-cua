// Send events to the chosen Wayland client's resources on Hyprland's event
// loop. The compositor's hardware cursor, focus and XKB state stay untouched.
#include <hyprland/src/plugins/PluginAPI.hpp>
#include <hyprland/src/Compositor.hpp>
#include <hyprland/src/event/EventBus.hpp>
#include <hyprland/src/desktop/view/window/WindowMetadata.hpp>
#include <hyprland/src/managers/SeatManager.hpp>
#include <hyprland/src/protocols/core/Compositor.hpp>
#include <hyprland/src/protocols/core/Seat.hpp>
#include <bitset>
#include <chrono>
#include <cmath>
#include <linux/input-event-codes.h>
#include <sstream>
#include <sys/pidfd.h>
#include <unordered_map>
#include <unistd.h>

namespace {
using namespace IPC::Socket1;

uint32_t now() {
    using namespace std::chrono;
    return duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count();
}

// One MCP operation can combine a drag with a chord. A pidfd closes the
// gesture even if the MCP process dies before its usual release sequence.
struct Gesture {
    pid_t peer = 0;
    uint64_t id = 0;
    int fd = -1;
    wl_event_source* watch = nullptr;
    WP<CWLSurfaceResource> pointer, keyboard;
    PHLWORKSPACEREF isolated;
    Vector2D offset;
    uint32_t buttons = 0;
    std::bitset<KEY_CNT> keys;
    xkb_state* state = nullptr;
};
Gesture held;
CHyprSignalListener onLock, onTakeover, onClose;

bool conflict(const SP<CWLSurfaceResource>& real, const SP<CWLSurfaceResource>& target) {
    return real && real != target && real->client() == target->client();
}

void finishKey(CWLKeyboardResource& k, bool background) {
    if (background)
        k.sendLeave();
    else if (auto hw = g_pSeatManager->m_keyboard.lock()) {
        const auto& real = hw->m_modifiersState;
        k.sendMods(real.depressed, real.latched, real.locked, real.group);
    }
}

void clear() {
    if (held.watch)
        wl_event_source_remove(held.watch);
    if (held.fd >= 0)
        close(held.fd);
    if (held.state)
        xkb_state_unref(held.state);
    held = {};
}

void release() {
    if (const auto s = held.pointer.lock(); s && held.buttons) {
        const auto real = g_pSeatManager->m_state.pointerFocus.lock();
        if (auto seat = g_pSeatManager->seatResourceForClient(s->client()); seat && !conflict(real, s)) {
            for (auto& weak : seat->m_pointers) {
                if (auto p = weak.lock(); p && p->good()) {
                    for (int i = 0; i < 32; ++i)
                        if (held.buttons & (1U << i))
                            p->sendButton(now(), BTN_LEFT + i, WL_POINTER_BUTTON_STATE_RELEASED);
                    if (s != real)
                        p->sendLeave();
                    p->sendFrame();
                }
            }
        }
    }
    if (const auto s = held.keyboard.lock(); s && held.keys.any()) {
        const auto real = g_pSeatManager->m_state.keyboardFocus.lock();
        if (auto seat = g_pSeatManager->seatResourceForClient(s->client()); seat && !conflict(real, s)) {
            for (auto& weak : seat->m_keyboards) {
                if (auto k = weak.lock(); k && k->good()) {
                    for (int i = 0; i < KEY_CNT; ++i)
                        if (held.keys[i])
                            k->sendKey(now(), i, WL_KEYBOARD_KEY_STATE_RELEASED);
                    finishKey(*k, s != real);
                }
            }
        }
    }
    clear();
}

bool observePeer(pid_t peer, uint64_t id) {
    if (held.watch)
        return true;
    held.fd = pidfd_open(peer, 0);
    if (held.fd < 0)
        return false;
    held.watch = wl_event_loop_add_fd(g_pCompositor->m_wlEventLoop, held.fd, WL_EVENT_READABLE,
        [](int, uint32_t, void*) { release(); return 0; }, nullptr);
    if (!held.watch) {
        clear();
        return false;
    }
    held.id = id;
    held.peer = peer;
    return true;
}

std::string keyEvent(const SP<CWLSurfaceResource>& surface, int code, bool down) {
    if (code < 1 || code >= KEY_CNT || held.keys[code] == down)
        return "invalid key transition";
    const auto real = g_pSeatManager->m_state.keyboardFocus.lock();
    if (conflict(real, surface))
        return "another surface of this client owns the keyboard";
    const auto seat = g_pSeatManager->seatResourceForClient(surface->client());
    if (!seat || (held.keys.any() && held.keyboard.lock() != surface))
        return "keyboard route changed";
    const auto device = g_pSeatManager->m_keyboard.lock();
    if (!device || !device->m_xkbKeymap)
        return "no keyboard layout";
    const bool first = held.keys.none();
    if (first) {
        held.state = xkb_state_new(device->m_xkbKeymap);
        if (!held.state)
            return "no XKB state";
        xkb_state_update_mask(held.state, 0, 0, 0, 0, 0, device->m_modifiersState.group);
        held.keyboard = surface;
    }
    const bool background = real != surface;
    bool sent = false;
    for (auto& weak : seat->m_keyboards) {
        if (auto k = weak.lock(); k && k->good()) {
            if (first) {
                if (background) {
                    wl_array empty{};
                    k->sendEnter(surface, &empty);
                }
                k->sendMods(0, 0, 0, device->m_modifiersState.group);
            }
            k->sendKey(now(), code, down ? WL_KEYBOARD_KEY_STATE_PRESSED : WL_KEYBOARD_KEY_STATE_RELEASED);
            sent = true;
        }
    }
    if (!sent) {
        if (first) {
            xkb_state_unref(held.state);
            held.state = nullptr;
        }
        return "client has no keyboard";
    }
    held.keys.set(code, down);
    xkb_state_update_key(held.state, code + 8, down ? XKB_KEY_DOWN : XKB_KEY_UP);
    for (auto& weak : seat->m_keyboards) {
        if (auto k = weak.lock(); k && k->good()) {
            if (held.keys.none())
                finishKey(*k, background);
            else
                k->sendMods(xkb_state_serialize_mods(held.state, XKB_STATE_MODS_DEPRESSED),
                            xkb_state_serialize_mods(held.state, XKB_STATE_MODS_LATCHED),
                            xkb_state_serialize_mods(held.state, XKB_STATE_MODS_LOCKED),
                            xkb_state_serialize_layout(held.state, XKB_STATE_LAYOUT_EFFECTIVE));
        }
    }
    if (held.keys.none()) {
        xkb_state_unref(held.state);
        held.state = nullptr;
        held.keyboard.reset();
    }
    return "ok";
}

std::string pointerEvent(const PHLWINDOW& window, const std::string& kind, Vector2D position, int a, int b) {
    const auto main = window->resource();
    const bool down = kind == "down", up = kind == "up", scroll = kind == "scroll";
    if (!down && !up && !scroll && kind != "move" && kind != "drag")
        return "invalid event";
    if ((down || up) && (a < 0 || a > 31))
        return "invalid button";
    const uint32_t bit = (down || up) ? 1U << a : 0;
    if ((down && (held.buttons & bit)) || (up && !(held.buttons & bit)) ||
        (kind == "drag" && !held.buttons))
        return "button state changed";

    SP<CWLSurfaceResource> surface;
    Vector2D local;
    if (held.buttons) {
        surface = held.pointer.lock();
        local = position + held.offset;
    } else {
        auto origin = window->backend().geometry().box.pos();
        std::tie(surface, local) = main->at(position + origin, true);
    }
    if (!surface || surface->client() != main->client())
        return "no input surface at point";
    const auto seat = g_pSeatManager->seatResourceForClient(surface->client());
    if (!seat)
        return "client has no seat";
    const auto real = g_pSeatManager->m_state.pointerFocus.lock();
    if (conflict(real, surface))
        return "another surface of this client owns the pointer";
    const bool background = real != surface;
    const auto time = now();
    bool sent = false;
    for (auto& weak : seat->m_pointers) {
        auto pointer = weak.lock();
        if (!pointer || !pointer->good())
            continue;
        if (background && !held.buttons)
            pointer->sendEnter(surface, local);
        if (down || up)
            pointer->sendButton(time, BTN_LEFT + a, down ? WL_POINTER_BUTTON_STATE_PRESSED : WL_POINTER_BUTTON_STATE_RELEASED);
        else {
            pointer->sendMotion(time, local);
            if (scroll) {
                pointer->sendFrame();
                if (pointer->version() >= WL_POINTER_AXIS_SOURCE_SINCE_VERSION)
                    pointer->sendAxisSource(WL_POINTER_AXIS_SOURCE_FINGER);
                if (a) pointer->sendAxis(time, WL_POINTER_AXIS_HORIZONTAL_SCROLL, a);
                if (b) pointer->sendAxis(time, WL_POINTER_AXIS_VERTICAL_SCROLL, b);
            }
        }
        pointer->sendFrame();
        if (background && !down && !(held.buttons & ~bit)) {
            pointer->sendLeave();
            pointer->sendFrame();
        }
        sent = true;
    }
    if (!sent)
        return "client has no pointer";
    if (down) {
        held.pointer = surface;
        held.offset = local - position;
        held.buttons |= bit;
    }
    if (up)
        held.buttons &= ~bit;
    return "ok";
}

// A hidden surface can be throttled on wl_surface.frame. Let the client
// paint, then acknowledge its next commit without blocking Hyprland. Several
// MCP processes observing the same window can share this pending repaint.
struct Repaint {
    CHyprSignalListener committed;
    Time::steady_tp deadline;
    bool pending = true;
};
std::unordered_map<uint64_t, Repaint> paints;

SResponse repaint(uint64_t id, int pid, bool start) {
    if (g_pSessionLockManager->isSessionLocked())
        return "locked";
    for (auto& window : Desktop::windowState()->windows()) {
        if (!window->mapped() || window->metadata().stableID() != id || window->backend().pid() != pid)
            continue;
        const auto main = window->resource();
        if (!main || window->isHidden())
            return "unavailable";
        if (auto it = paints.find(id); it != paints.end()) {
            if (it->second.pending && Time::steadyNow() < it->second.deadline)
                return "pending";
            paints.erase(it);
        }
        if (!start || main->m_current.callbacks.empty())
            return "ready";
        auto& paint = paints[id];
        paint.deadline = Time::steadyNow() + std::chrono::milliseconds(250);
        paint.committed = main->m_events.commit.listen([id] {
            if (auto it = paints.find(id); it != paints.end())
                it->second.pending = false;
        });
        main->frame(Time::steadyNow());
        return "pending";
    }
    return "unavailable";
}

SResponse send(const SRequest& req) {
    if (req.command == "selvedge-input status")
        return held.watch && held.peer == req.pid ? "held" : "idle";
    std::istringstream in(req.command);
    std::string command, kind;
    uint64_t id;
    int pid, x, y, width, height, a, b;
    double px, py;
    if (req.command.starts_with("selvedge-input repaint ") || req.command.starts_with("selvedge-input check ")) {
        if (!(in >> command >> kind >> id >> pid))
            return "invalid repaint request";
        return repaint(id, pid, kind == "repaint");
    }
    if (!(in >> command >> id >> pid >> x >> y >> width >> height >> kind >> px >> py >> a >> b)
        || command != "selvedge-input" || !std::isfinite(px) || !std::isfinite(py)
        || std::abs(px) > 1e6 || std::abs(py) > 1e6 || req.pid <= 0)
        return "invalid input request";
    if ((held.buttons && held.pointer.expired()) || (held.keys.any() && held.keyboard.expired()))
        release();
    // A lock, takeover or closed surface may already have released all
    // controls. Acknowledge cleanup without sending to a replacement.
    const bool releasing = kind == "up" || kind == "key-up";
    if (releasing && (!held.watch || held.peer != req.pid || held.id != id))
        return "ok";
    if (held.watch && (held.peer != req.pid || held.id != id))
        return "another gesture is active";
    if (g_pSessionLockManager->isSessionLocked() || g_pSeatManager->m_seatGrab) {
        release();
        return "desktop locked or grabbed";
    }
    PHLWINDOW window;
    for (auto& w : Desktop::windowState()->windows()) {
        if (w->mapped() && w->metadata().stableID() == id && w->backend().pid() == pid) {
            window = w;
            break;
        }
    }
    if (!window || window->backend().isX11() || !window->resource() || !window->m_workspace) {
        if (releasing)
            release();
        return "expected a native Wayland window";
    }
    const bool isolated = window->workspaceAddress() == "special:selvedge";
    if (!releasing && (window->workspaceAddress() == "special:minimized" ||
                      (isolated && window->m_workspace->visible())))
        return "window is minimized or under user control";
    const bool key = kind == "key-down" || kind == "key-up";
    const auto box = window->getWindowMainSurfaceBox();
    if (!releasing && (!window->acceptsInput() || window->isHidden() ||
        (!key && (int(box.x) != x || int(box.y) != y || int(box.w) != width || int(box.h) != height))))
        return "window geometry or input route changed";
    if ((kind == "down" || kind == "key-down") && !observePeer(req.pid, id))
        return "cannot watch the input client";
    if (held.watch && isolated)
        held.isolated = window->m_workspace;
    auto result = key ? keyEvent(window->resource(), a, kind == "key-down")
                      : pointerEvent(window, kind, {px, py}, a, b);
    // Losing the original client resource must not leave the next MCP
    // request blocked behind a gesture whose release can never succeed.
    if (releasing && result != "ok")
        release();
    else if (held.keys.none() && !held.buttons)
        clear();
    return result;
}
}

APICALL EXPORT std::string PLUGIN_API_VERSION() { return HYPRLAND_API_VERSION; }

APICALL EXPORT PLUGIN_DESCRIPTION_INFO PLUGIN_INIT(HANDLE handle) {
    if (std::string(__hyprland_api_get_hash()) != __hyprland_api_get_client_hash())
        throw std::runtime_error("Rebuild Selvedge against the running Hyprland version");
    if (!HyprlandAPI::registerHyprCtlCommand(handle, {"selvedge-input ", IPC::Socket1::COMMAND_MATCH_PREFIX, send}))
        throw std::runtime_error("Cannot register Selvedge input");
    onLock = g_pSessionLockManager->m_events.lock.listen(release);
    onTakeover = Event::bus()->m_events.workspace.specialActive.listen([](const PHLWORKSPACE& ws, const PHLMONITOR&) {
        if (ws && held.isolated.lock() == ws)
            release();
    });
    onClose = Event::bus()->m_events.window.close.listen([](const PHLWINDOW& window) {
        if (window)
            paints.erase(window->metadata().stableID());
        if (window && held.id == window->metadata().stableID())
            release();
    });
    return {"selvedge-input", "Window-directed input for Selvedge", "Selvedge", "1.0"};
}

APICALL EXPORT void PLUGIN_EXIT() {
    onLock.reset();
    onTakeover.reset();
    onClose.reset();
    paints.clear();
    release();
}
