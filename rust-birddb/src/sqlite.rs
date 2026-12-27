//! Minimal SQLite wrapper for the SQLite shipped with Windows.
//!
//! Why not rusqlite/libsqlite3-sys?
//!   The existing Windows GNU Rust toolchain has no C compiler (`gcc`/`cl`/`cc`),
//!   and `libsqlite3-sys` bundled needs one to compile sqlite3.c. Windows ships
//!   `winsqlite3.dll` in System32; we load it dynamically through kernel32 and
//!   call only the stable C API. No extra crate, no Python subprocess.
//!
//! 0.3.0 adds the write-side primitives needed by `group` / `score`:
//! parameter binding, executing statements with parameters, changes counts,
//! reset, and a read-write open mode. Read-only behaviour is unchanged.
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
const SQLITE_OPEN_READWRITE: c_int = 0x0000_0002;
const SQLITE_NULL: c_int = 5;
/// sqlite3_bind_* destructor sentinel: SQLite makes its own copy.
const SQLITE_TRANSIENT: *mut c_void = (!0usize) as *mut c_void;

type FnOpenV2 = unsafe extern "C" fn(*const c_char, *mut *mut c_void, c_int, *const c_char) -> c_int;
type FnClose = unsafe extern "C" fn(*mut c_void) -> c_int;
type FnErrmsg = unsafe extern "C" fn(*mut c_void) -> *const c_char;
type FnPrepareV2 = unsafe extern "C" fn(*mut c_void, *const c_char, c_int, *mut *mut c_void, *mut *const c_char) -> c_int;
type FnStep = unsafe extern "C" fn(*mut c_void) -> c_int;
type FnFinalize = unsafe extern "C" fn(*mut c_void) -> c_int;
type FnReset = unsafe extern "C" fn(*mut c_void) -> c_int;
type FnClearBindings = unsafe extern "C" fn(*mut c_void) -> c_int;
type FnBindInt64 = unsafe extern "C" fn(*mut c_void, c_int, i64) -> c_int;
type FnBindDouble = unsafe extern "C" fn(*mut c_void, c_int, f64) -> c_int;
type FnBindText = unsafe extern "C" fn(*mut c_void, c_int, *const c_char, c_int, *mut c_void) -> c_int;
type FnBindNull = unsafe extern "C" fn(*mut c_void, c_int) -> c_int;
type FnChanges = unsafe extern "C" fn(*mut c_void) -> c_int;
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
    reset: FnReset,
    clear_bindings: FnClearBindings,
    bind_int64: FnBindInt64,
    bind_double: FnBindDouble,
    bind_text: FnBindText,
    bind_null: FnBindNull,
    changes: FnChanges,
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
            reset: sym!("sqlite3_reset", FnReset),
            clear_bindings: sym!("sqlite3_clear_bindings", FnClearBindings),
            bind_int64: sym!("sqlite3_bind_int64", FnBindInt64),
            bind_double: sym!("sqlite3_bind_double", FnBindDouble),
            bind_text: sym!("sqlite3_bind_text", FnBindText),
            bind_null: sym!("sqlite3_bind_null", FnBindNull),
            changes: sym!("sqlite3_changes", FnChanges),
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

/// Bind value for a `?` parameter. Mirrors what Python's sqlite3 binds.
#[derive(Debug, Clone, Copy)]
pub enum Value<'a> {
    Null,
    Integer(i64),
    Real(f64),
    Text(&'a str),
}

pub struct Connection {
    api: Api,
    db: *mut c_void,
}

impl Connection {
    fn open_with(path: &str, flags: c_int, timeout_ms: c_int) -> Result<Connection, String> {
        let api = Api::load()?;
        let cpath = CString::new(path.as_bytes()).map_err(|_| "database path contains NUL".to_string())?;
        let mut db: *mut c_void = ptr::null_mut();
        let rc = unsafe { (api.open_v2)(cpath.as_ptr(), &mut db, flags, ptr::null()) };
        if rc != SQLITE_OK {
            let msg = api.message(db);
            if !db.is_null() {
                unsafe { (api.close)(db) };
            }
            return Err(format!("open {} failed: {}", path, msg));
        }
        unsafe { (api.busy_timeout)(db, timeout_ms) };
        Ok(Connection { api, db })
    }

    pub fn open_readonly(path: &str) -> Result<Connection, String> {
        Self::open_with(path, SQLITE_OPEN_READONLY, 5000)
    }

    /// Open an existing database read-write (never creates a new file).
    /// Timeout matches birddb.py's `sqlite3.connect(..., timeout=60)`.
    pub fn open_readwrite(path: &str) -> Result<Connection, String> {
        Self::open_with(path, SQLITE_OPEN_READWRITE, 60_000)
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

    /// Prepare + bind + step to completion. Returns sqlite3_changes().
    pub fn execute(&self, sql: &str, params: &[Value<'_>]) -> Result<usize, String> {
        let mut st = self.prepare(sql)?;
        st.bind_all(params)?;
        while st.step()? {}
        Ok(self.changes().max(0) as usize)
    }

    /// sqlite3_changes(): rows changed by the most recent INSERT/UPDATE/DELETE.
    pub fn changes(&self) -> i64 {
        unsafe { (self.api.changes)(self.db) as i64 }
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

    pub fn bind(&mut self, index: c_int, value: Value<'_>) -> Result<(), String> {
        let rc = unsafe {
            match value {
                Value::Null => (self.api.bind_null)(self.st, index),
                Value::Integer(v) => (self.api.bind_int64)(self.st, index, v),
                Value::Real(v) => (self.api.bind_double)(self.st, index, v),
                Value::Text(s) => {
                    let bytes = s.as_bytes();
                    (self.api.bind_text)(
                        self.st,
                        index,
                        bytes.as_ptr() as *const c_char,
                        bytes.len() as c_int,
                        SQLITE_TRANSIENT,
                    )
                }
            }
        };
        if rc != SQLITE_OK {
            Err(self.api.message(self.db))
        } else {
            Ok(())
        }
    }

    pub fn bind_all(&mut self, params: &[Value<'_>]) -> Result<(), String> {
        for (i, p) in params.iter().enumerate() {
            self.bind(i as c_int + 1, *p)?;
        }
        Ok(())
    }

    /// Reset after SQLITE_DONE, keeping current bindings (we re-bind every row).
    pub fn reset(&mut self) -> Result<(), String> {
        let rc = unsafe { (self.api.reset)(self.st) };
        if rc != SQLITE_OK {
            Err(self.api.message(self.db))
        } else {
            Ok(())
        }
    }

    pub fn clear_bindings(&mut self) -> Result<(), String> {
        let rc = unsafe { (self.api.clear_bindings)(self.st) };
        if rc != SQLITE_OK {
            Err(self.api.message(self.db))
        } else {
            Ok(())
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

    /// NULL -> None, otherwise Some(text). Needed for `dir` / `t0` / `t1`.
    pub fn opt_text(&self, col: c_int) -> Option<String> {
        if self.is_null(col) {
            None
        } else {
            Some(self.text(col))
        }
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
