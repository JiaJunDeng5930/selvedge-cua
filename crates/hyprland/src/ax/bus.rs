//! AT-SPI references consist of the exporting connection's unique D-Bus
//! name and an object path. A tree index cannot identify a control after edits.
use gio::{
    DBusConnection as Bus, DBusConnectionFlags as Flags,
    glib::{
        Variant,
        variant::{FromVariant, ObjectPath, ToVariant},
    },
};
use std::{collections::HashMap, sync::OnceLock};

pub(super) type Object = (String, ObjectPath);
pub(super) type Properties = HashMap<String, Variant>;

fn request(
    bus: &Bus,
    name: &str,
    path: &str,
    interface: &str,
    method: &str,
    args: impl ToVariant,
) -> Result<Variant, String> {
    bus.call_sync(
        Some(name),
        path,
        interface,
        method,
        Some(&args.to_variant()),
        None,
        gio::DBusCallFlags::NONE,
        750,
        gio::Cancellable::NONE,
    )
    .map_err(|e| format!("AT-SPI {method}: {e}"))
}

pub(super) fn connect() -> Result<&'static Bus, String> {
    static BUS: OnceLock<Bus> = OnceLock::new();
    if let Some(bus) = BUS.get() {
        return Ok(bus);
    }
    let address = if let Ok(a) = std::env::var("AT_SPI_BUS_ADDRESS") {
        a
    } else {
        let session = gio::bus_get_sync(gio::BusType::Session, gio::Cancellable::NONE)
            .map_err(|e| e.to_string())?;
        request(
            &session,
            "org.a11y.Bus",
            "/org/a11y/bus",
            "org.a11y.Bus",
            "GetAddress",
            (),
        )?
        .get::<(String,)>()
        .ok_or("No AT-SPI bus address")?
        .0
    };
    let bus = Bus::for_address_sync(
        &address,
        Flags::AUTHENTICATION_CLIENT | Flags::MESSAGE_BUS_CONNECTION,
        None,
        gio::Cancellable::NONE,
    )
    .map_err(|e| e.to_string())?;
    let _ = BUS.set(bus);
    Ok(BUS.get().expect("initialized accessibility bus"))
}

impl Element {
    pub fn new(object: Object) -> Result<Self, String> {
        if !gio::dbus_is_unique_name(&object.0) || object.1.as_str() == "/org/a11y/atspi/null" {
            return Err("Invalid AT-SPI object reference".into());
        }
        Ok(Self {
            name: object.0,
            path: object.1,
        })
    }

    pub fn pid(&self) -> Result<i32, String> {
        let reply = request(
            connect()?,
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "GetConnectionUnixProcessID",
            (&self.name,),
        )?;
        reply
            .get::<(u32,)>()
            .and_then(|(pid,)| i32::try_from(pid).ok())
            .ok_or_else(|| "No AT-SPI PID".into())
    }
    pub fn call<R: FromVariant>(
        &self,
        interface: &str,
        method: &str,
        args: impl ToVariant,
    ) -> Result<R, String> {
        let interface = format!("org.a11y.atspi.{interface}");
        let value = request(connect()?, &self.name, &self.path, &interface, method, args)?;
        value
            .get()
            .ok_or_else(|| format!("Unexpected AT-SPI {method} reply ({})", value.type_()))
    }
    pub fn property<R: FromVariant>(&self, interface: &str, name: &str) -> Result<R, String> {
        request(
            connect()?,
            &self.name,
            &self.path,
            "org.freedesktop.DBus.Properties",
            "Get",
            (format!("org.a11y.atspi.{interface}"), name),
        )?
        .get::<(Variant,)>()
        .and_then(|(v,)| v.get())
        .ok_or_else(|| format!("Invalid AT-SPI {interface}.{name}"))
    }

    pub fn set_value(&self, value: f64) -> Result<(), String> {
        request(
            connect()?,
            &self.name,
            &self.path,
            "org.freedesktop.DBus.Properties",
            "Set",
            ("org.a11y.atspi.Value", "CurrentValue", value.to_variant()),
        )?;
        Ok(())
    }

    pub fn properties(&self) -> Result<Properties, String> {
        let result = request(
            connect()?,
            &self.name,
            &self.path,
            "org.freedesktop.DBus.Properties",
            "GetAll",
            ("org.a11y.atspi.Accessible",),
        );
        match result {
            Ok(reply) => reply
                .get::<(Properties,)>()
                .map(|v| v.0)
                .ok_or_else(|| "Invalid AT-SPI properties".into()),
            // Qt's virtual accessible objects implement Get but reject GetAll.
            Err(e) if e.contains("UnknownInterface") || e.contains("UnknownMethod") => {
                let mut props = Properties::new();
                let count: i32 = self.property("Accessible", "ChildCount")?;
                props.insert("ChildCount".into(), count.to_variant());
                for key in ["Name", "Description"] {
                    if let Ok(s) = self.property::<String>("Accessible", key) {
                        props.insert(key.into(), s.to_variant());
                    }
                }
                Ok(props)
            }
            Err(e) => Err(e),
        }
    }

    fn descendant(&self, object: Object) -> Result<Self, String> {
        let child = Self::new(object)?;
        if child.name != self.name {
            return Err("AT-SPI subtree changed exporting application".into());
        }
        Ok(child)
    }
    pub fn children(&self) -> Result<Vec<Element>, String> {
        let (children,): (Vec<Object>,) = self.call("Accessible", "GetChildren", ())?;
        children
            .into_iter()
            .map(|obj| self.descendant(obj))
            .collect()
    }
    pub fn child(&self, index: usize) -> Result<Element, String> {
        let (obj,) = self.call("Accessible", "GetChildAtIndex", (index as i32,))?;
        self.descendant(obj)
    }
    pub fn state(&self) -> Result<State, String> {
        let (bits,): (Vec<u32>,) = self.call("Accessible", "GetState", ())?;
        let state = State(*bits.first().ok_or("No AT-SPI state")?);
        if state.has(6) {
            return Err("Defunct AT-SPI element".into());
        }
        Ok(state)
    }
    pub fn role(&self) -> Result<Role, String> {
        let (role,) = self.call::<(u32,)>("Accessible", "GetRole", ())?;
        Ok(Role::from(role))
    }
    pub fn interfaces(&self) -> Result<Vec<String>, String> {
        self.call::<(Vec<String>,)>("Accessible", "GetInterfaces", ())
            .map(|v| v.0)
    }
    pub fn actions(&self) -> Result<Vec<String>, String> {
        let (actions,): (Vec<(String, String, String)>,) = self.call("Action", "GetActions", ())?;
        Ok(actions
            .into_iter()
            .map(|(name, _, _)| name.to_ascii_lowercase())
            .collect())
    }
    pub fn text(&self) -> Result<String, String> {
        self.call::<(String,)>("Text", "GetText", (0i32, -1i32))
            .map(|v| v.0)
    }
    pub fn under(&self, root: &Element) -> Result<bool, String> {
        let mut current = self.clone();
        for _ in 0..=64 {
            if &current == root {
                return Ok(true);
            }
            let parent = current.property("Accessible", "Parent")?;
            current = current.descendant(parent)?;
        }
        Ok(false)
    }
}

#[derive(Debug, Clone, Eq, PartialEq)]
pub(super) struct Element {
    name: String,
    path: ObjectPath,
}

// AT-SPI StateType bits from atspi-constants.h.
#[derive(Clone, Copy)]
pub(super) struct State(u32);
impl State {
    fn has(self, bit: u32) -> bool {
        self.0 & (1 << bit) != 0
    }
    pub fn checked(self) -> bool {
        self.has(4)
    }
    pub fn editable(self) -> bool {
        self.has(7)
    }
    pub fn enabled(self) -> bool {
        // GTK 4 exposes SENSITIVE without ENABLED on interactive controls.
        self.has(8) || self.has(24)
    }
    pub fn focused(self) -> bool {
        self.has(12)
    }
    pub fn multiline(self) -> bool {
        self.has(17)
    }
}

pub(super) fn roots(pid: i32) -> Result<Vec<(Element, String)>, String> {
    let apps = request(
        connect()?,
        "org.a11y.atspi.Registry",
        "/org/a11y/atspi/accessible/root",
        "org.a11y.atspi.Accessible",
        "GetChildren",
        (),
    )?
    .get::<(Vec<Object>,)>()
    .ok_or("No AT-SPI registry")?
    .0;
    let mut roots = vec![];
    for app in apps {
        let app = Element::new(app)?;
        if app.pid().ok() != Some(pid) {
            continue;
        }
        for child in app.children()? {
            if child.pid()? != pid {
                continue;
            }
            let title = child.property("Accessible", "Name")?;
            roots.push((child, title));
        }
    }
    Ok(roots)
}

// AtspiRole is the wire ABI. GetRoleName varies even within a single
// toolkit ("text box" and "text" both denote ATSPI_ROLE_TEXT).
#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Role {
    Window,
    Dialog,
    Text,
    Entry,
    Password,
    Static,
    Button,
    Check,
    Switch,
    Radio,
    Combo,
    MenuBar,
    Menu,
    MenuItem,
    List,
    Row,
    Table,
    Cell,
    Link,
    Image,
    Heading,
    Document,
    Form,
    Slider,
    ScrollArea,
    ScrollBar,
    Toolbar,
    Tab,
    TabGroup,
    Separator,
    Group,
}

impl From<u32> for Role {
    fn from(id: u32) -> Self {
        match id {
            23 | 69 => Self::Window,
            2 | 16 => Self::Dialog,
            61 => Self::Text,
            79 => Self::Entry,
            40 => Self::Password,
            29 | 54 | 60 | 73 | 116 => Self::Static,
            43 | 129 => Self::Button,
            7 | 62 => Self::Check,
            130 => Self::Switch,
            44 => Self::Radio,
            11 => Self::Combo,
            34 => Self::MenuBar,
            33 | 41 => Self::Menu,
            8 | 35 | 45 => Self::MenuItem,
            31 | 98 => Self::List,
            32 | 90 | 91 => Self::Row,
            55 | 66 => Self::Table,
            56 => Self::Cell,
            88 => Self::Link,
            26 | 27 => Self::Image,
            83 => Self::Heading,
            82 | 94 | 95 => Self::Document,
            87 => Self::Form,
            51 => Self::Slider,
            49 => Self::ScrollArea,
            48 => Self::ScrollBar,
            63 => Self::Toolbar,
            37 => Self::Tab,
            38 => Self::TabGroup,
            50 => Self::Separator,
            _ => Self::Group,
        }
    }
}
