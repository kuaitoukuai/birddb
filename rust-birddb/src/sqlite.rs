//! Minimal read-only SQLite wrapper for the SQLite shipped with Windows.
//!
//! Why not rusqlite/libsqlite3-sys?
//!   The existing Windows GNU Rust toolchain has no C compiler (`gcc`/`cl`/`cc`),
//!   and `libsqlite3-sys` bundled needs one to compile sqlite3.c. Windows ships
//!   `winsqlite3.dll` in System32; we load it dynamically through kernel32 and
//!   call only the stable read-only C API. No extra crate, no Python subprocess.
use std::ffi::{c_char, c_int, c_void, CStr, CString};
use std::marker::PhantomData;
use std::mem::transmute;
use std::ptr;

#[link(name = "kernel32")]
unsafe extern "system" {
    fn LoadLibraryW(name: *const u16) -> *mut c_void;
    fn GetProcAddress(module: *mut c_void, name: *const c_char) -> *mut c_void;
    fn FreeLibrary(module: *mut c_void) -> c_int;
}

const SQLITE_OK: c_int = 0;
const SQLITE_ROW: c_int = 100;
const SQLITE_DONE: c_int = 101;
const SQLITE_OPEN_READONLY: c_int = 0x0000_0001;
const SQLITE_NULL: c_int = 5;

type FnOpenV2 = unsafe extern "C" fn(*const c_char, *mut *mut c_void, c_int, *const c_char) -> c_int;
type FnClose = unsafe extern "C" fn(*mut c_void) -> c_int;
type FnErrmsg = unsafe extern "C" fn(*mut c_void) -> *const c_char;
type FnPrepareV2 = unsafe extern "C" fn(*mut c_void, *const c_char, c_int, *mut *mut c_void, *mut *const c_char) -> c_int;
type FnStep = unsafe extern "C" fn(*mut c_void) -> c_int;
type FnFinalize = unsafe extern "C" fn(*mut c_void) -> c_int;
type FnColumnType = unsafe extern "C" fn(*mut c_void, c_int) -> c_int;
type FnColumnInt64 = unsafe extern "C" fn(*mut c_void, c_int) -> i64;
type FnColumnDouble = unsafe extern "C" fn(*mut c_void, c_int) -> f64;
type FnColumnText = unsafe extern "C" fn(*mut c_void, c_int) -> *const u8;
type FnColumnBytes = unsafe extern "C" fn(*mut c_void, c_int) -> c_int;
type FnBusyTimeout = unsafe extern "C" fn(*mut c_void, c_int) -> c_int;

pub struct Api {
    module: *mut c_void,
    open_v2: FnOpenV2,
    close: FnClose,
    errmsg: FnErrmsg,
    prepare_v2: FnPrepareV2,
    step: FnStep,
    finalize: FnFinalize,
    column_type: FnColumnType,
    column_int64: FnColumnInt64,
    column_double: FnColumnDouble,
    column_text: FnColumnText,
    column_bytes: FnColumnBytes,
    busy_timeout: FnBusyTimeout,
}

impl Drop for Api {
    fn drop(&mut self) {
        if !self.module.is_null() {
            unsafe { FreeLibrary(self.module) };
        }
    }
}

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

impl Api {
    fn load() -> Result<Api, String> {
        let dll = std::env::var("WINDIR")
            .map(|w| format!("{}\\System32\\winsqlite3.dll", w))
            .unwrap_or_else(|_| "winsqlite3.dll".to_string());
        let w = wide(&dll);
        let module = unsafe { LoadLibraryW(w.as_ptr()) };
        if module.is_null() {
            return Err(format!(
                "cannot load {} (Windows built-in winsqlite3.dll is required)",
                dll
            ));
        }
        macro_rules! sym {
            ($name:literal, $ty:ty) => {{
                let cname = CString::new($name).unwrap();
                let p = unsafe { GetProcAddress(module, cname.as_ptr()) };
                if p.is_null() {
                    unsafe { FreeLibrary(module) };
                    return Err(format!("winsqlite3.dll missing symbol {}", $name));
                }
                // function pointer and data pointer have the same size on Windows
                unsafe { transmute::<*mut c_void, $ty>(p) }
            }};
        }
        Ok(Api {
            module,
            open_v2: sym!("sqlite3_open_v2", FnOpenV2),
            close: sym!("sqlite3_close", FnClose),
            errmsg: sym!("sqlite3_errmsg", FnErrmsg),
            prepare_v2: sym!("sqlite3_prepare_v2", FnPrepareV2),
            step: sym!("sqlite3_step", FnStep),
            finalize: sym!("sqlite3_finalize", FnFinalize),
            column_type: sym!("sqlite3_column_type", FnColumnType),
            column_int64: sym!("sqlite3_column_int64", FnColumnInt64),
            column_double: sym!("sqlite3_column_double", FnColumnDouble),
            column_text: sym!("sqlite3_column_text", FnColumnText),
            column_bytes: sym!("sqlite3_column_bytes", FnColumnBytes),
            busy_timeout: sym!("sqlite3_busy_timeout", FnBusyTimeout),
        })
    }

    fn message(&self, db: *mut c_void) -> String {
        if db.is_null() {
            return "unknown sqlite error".to_string();
        }
        let p = unsafe { (self.errmsg)(db) };
        if p.is_null() {
            return "unknown sqlite error".to_string();
        }
        unsafe { CStr::from_ptr(p) }.to_string_lossy().into_owned()
    }
}

pub struct Connection {
    api: Api,
    db: *mut c_void,
}

impl Connection {
    pub fn open_readonly(path: &str) -> Result<Connection, String> {
        let api = Api::load()?;
        let cpath = CString::new(path.as_bytes()).map_err(|_| "database path contains NUL".to_string())?;
        let mut db: *mut c_void = ptr::null_mut();
        let rc = unsafe { (api.open_v2)(cpath.as_ptr(), &mut db, SQLITE_OPEN_READONLY, ptr::null()) };
        if rc != SQLITE_OK {
            let msg = api.message(db);
            if !db.is_null() {
                unsafe { (api.close)(db) };
            }
            return Err(format!("open {} failed: {}", path, msg));
        }
        unsafe { (api.busy_timeout)(db, 5000) };
        Ok(Connection { api, db })
    }

    pub fn prepare<'a>(&'a self, sql: &str) -> Result<Statement<'a>, String> {
        let csql = CString::new(sql).map_err(|_| "SQL contains NUL".to_string())?;
        let mut st: *mut c_void = ptr::null_mut();
        let rc = unsafe {
            (self.api.prepare_v2)(self.db, csql.as_ptr(), -1, &mut st, ptr::null_mut())
        };
        if rc != SQLITE_OK {
            return Err(self.api.message(self.db));
        }
        Ok(Statement { api: &self.api, db: self.db, st, _conn: PhantomData })
    }
}

impl Drop for Connection {
    fn drop(&mut self) {
        if !self.db.is_null() {
            unsafe { (self.api.close)(self.db) };
            self.db = ptr::null_mut();
        }
    }
}

pub struct Statement<'a> {
    api: &'a Api,
    db: *mut c_void,
    st: *mut c_void,
    _conn: PhantomData<&'a Connection>,
}

impl<'a> Statement<'a> {
    /// true = a row is available; false = done.
    pub fn step(&mut self) -> Result<bool, String> {
        let rc = unsafe { (self.api.step)(self.st) };
        match rc {
            SQLITE_ROW => Ok(true),
            SQLITE_DONE => Ok(false),
            _ => Err(self.api.message(self.db)),
        }
    }

    pub fn is_null(&self, col: c_int) -> bool {
        unsafe { (self.api.column_type)(self.st, col) == SQLITE_NULL }
    }

    pub fn int64(&self, col: c_int) -> i64 {
        unsafe { (self.api.column_int64)(self.st, col) }
    }

    pub fn double(&self, col: c_int) -> f64 {
        unsafe { (self.api.column_double)(self.st, col) }
    }

    pub fn text(&self, col: c_int) -> String {
        if self.is_null(col) {
            return String::new();
        }
        let p = unsafe { (self.api.column_text)(self.st, col) };
        let n = unsafe { (self.api.column_bytes)(self.st, col) };
        if p.is_null() || n <= 0 {
            return String::new();
        }
        let bytes = unsafe { std::slice::from_raw_parts(p, n as usize) };
        String::from_utf8_lossy(bytes).into_owned()
    }
}

impl<'a> Drop for Statement<'a> {
    fn drop(&mut self) {
        if !self.st.is_null() {
            unsafe { (self.api.finalize)(self.st) };
            self.st = ptr::null_mut();
        }
    }
}
