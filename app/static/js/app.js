// =========================================================================
// BioControl ZKTeco SenseFace 2A — Frontend Controller
// =========================================================================

let currentDevices = [];
let currentEmployees = [];
let currentShifts = [];
let currentDepartments = [];
let currentUser = null;

// =========================================================================
// AUTHENTICATION & SESSION MANAGEMENT PROFESIONAL
// =========================================================================
// La sesión vive en una cookie HttpOnly que el navegador envía sola y que JavaScript no puede
// leer (protección ante XSS). Aquí solo se guarda un indicador de "sesión activa", sin el token.
function getAuthToken() {
  return sessionStorage.getItem("bio_session_active") === "1" ? "cookie" : "";
}

function setAuthToken(token) {
  try { localStorage.removeItem("bio_token"); } catch (e) { /* limpieza de versiones anteriores */ }
  if (token) sessionStorage.setItem("bio_session_active", "1");
  else sessionStorage.removeItem("bio_session_active");
}

function formatDateTimeClean(dtStr) {
  if (!dtStr) return "Nunca";
  return String(dtStr).replace("T", " ").split(".")[0];
}

function togglePasswordVisibility(inputId, iconId) {
  const input = document.getElementById(inputId);
  const icon = document.getElementById(iconId);
  if (!input || !icon) return;
  if (input.type === "password") {
    input.type = "text";
    icon.className = "fa-solid fa-eye-slash text-sm";
  } else {
    input.type = "password";
    icon.className = "fa-solid fa-eye text-sm";
  }
}

function showLoginScreen(message = "", type = "info") {
  const appLayout = document.getElementById("main-app-layout");
  const loginScreen = document.getElementById("login-screen");
  if (appLayout) appLayout.classList.add("hidden");
  if (loginScreen) {
    loginScreen.classList.remove("hidden");
    const alertEl = document.getElementById("login-screen-alert");
    if (alertEl) {
      if (message) {
        alertEl.classList.remove("hidden");
        alertEl.className = type === "error"
          ? "p-3.5 rounded-xl text-xs flex items-center gap-2.5 bg-rose-50 border border-rose-200 text-rose-700 shadow-sm"
          : "p-3.5 rounded-xl text-xs flex items-center gap-2.5 bg-sky-50 border border-sky-200 text-sky-700 shadow-sm";
        alertEl.innerHTML = `<i class="fa-solid ${type === 'error' ? 'fa-circle-exclamation' : 'fa-circle-info'} text-sm"></i><span>${escapeHtml(message)}</span>`;
      } else {
        alertEl.classList.add("hidden");
      }
    }
    const userInput = document.getElementById("login-screen-username");
    if (userInput) {
      setTimeout(() => userInput.focus(), 80);
    }
  }
}

function showAppLayout() {
  const appLayout = document.getElementById("main-app-layout");
  const loginScreen = document.getElementById("login-screen");
  if (loginScreen) loginScreen.classList.add("hidden");
  if (appLayout) appLayout.classList.remove("hidden");
}

async function checkAuthSession() {
  try {
    const res = await fetch("/api/auth/me", { credentials: "same-origin" });
    if (res.ok) {
      setAuthToken("cookie");
      const user = await res.json();
      currentUser = user;
      updateUserNavbar(user);
      applyRoleAndModulePermissions(user);
      showAppLayout();
      return true;
    } else {
      const hadSession = !!getAuthToken();
      setAuthToken(null);
      showLoginScreen(hadSession ? "Tu sesión ha expirado. Por favor ingresa nuevamente." : "", hadSession ? "error" : "info");
      return false;
    }
  } catch (err) {
    console.error("Error al verificar sesión:", err);
    showLoginScreen();
    return false;
  }
}

function updateUserNavbar(user) {
  currentUser = user;
  const nameEl = document.getElementById("user-display-name");
  const roleEl = document.getElementById("user-display-role");
  const iconEl = document.getElementById("user-avatar-icon");
  if (nameEl && user) nameEl.textContent = user.username || user.full_name;
  if (roleEl && user) {
    const isAdmin = user.role === "admin";
    const ROLE_LABELS = { admin: "ADMIN", supervisor: "SUPERVISOR", operator: "OPERADOR", user: "SUPERVISOR" };
    roleEl.textContent = ROLE_LABELS[user.role] || "OPERADOR";
    roleEl.className = isAdmin
      ? "text-[10px] font-bold px-2 py-0.5 rounded-full bg-purple-100 text-purple-700 border border-purple-200"
      : "text-[10px] font-bold px-2 py-0.5 rounded-full bg-sky-100 text-sky-700 border border-sky-200";
  }
  if (iconEl && user) {
    iconEl.className = user.role === "admin"
      ? "w-8 h-8 rounded-full bg-purple-600 flex items-center justify-center text-xs font-bold text-white shadow"
      : "w-8 h-8 rounded-full bg-zkblue-600 flex items-center justify-center text-xs font-bold text-white shadow";
    iconEl.textContent = (user.username || "U")[0].toUpperCase();
  }
}

async function submitLoginScreen(e) {
  e.preventDefault();
  const u = document.getElementById("login-screen-username").value.trim();
  const p = document.getElementById("login-screen-password").value;
  const alertEl = document.getElementById("login-screen-alert");
  const btn = document.getElementById("btn-login-submit");

  if (!u || !p) return;

  if (alertEl) alertEl.classList.add("hidden");
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = `<i class="fa-solid fa-spinner fa-spin"></i><span>Validando credenciales...</span>`;
  }

  try {
    const res = await fetch("/api/auth/login", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: u, password: p })
    });

    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      const errMsg = err.detail || "Usuario o contraseña incorrectos";
      if (alertEl) {
        alertEl.classList.remove("hidden");
        alertEl.className = "p-3.5 rounded-xl text-xs flex items-center gap-2.5 bg-rose-50 border border-rose-200 text-rose-700 shadow-sm animate-pulse";
        alertEl.innerHTML = `<i class="fa-solid fa-circle-exclamation text-sm"></i><span>${escapeHtml(errMsg)}</span>`;
      }
      return;
    }

    const data = await res.json();
    setAuthToken("cookie");
    currentUser = data.user;
    updateUserNavbar(data.user);
    applyRoleAndModulePermissions(data.user);
    showAppLayout();
    showToast(`Bienvenido al sistema, ${data.user.full_name || data.user.username}`, "success");

    // Limpiar campo de contraseña
    const pwdInput = document.getElementById("login-screen-password");
    if (pwdInput) pwdInput.value = "";

    // Cargar datos del sistema
    loadInitialData();
  } catch (err) {
    if (alertEl) {
      alertEl.classList.remove("hidden");
      alertEl.className = "p-3.5 rounded-xl text-xs flex items-center gap-2.5 bg-rose-50 border border-rose-200 text-rose-700 shadow-sm";
      alertEl.innerHTML = `<i class="fa-solid fa-triangle-exclamation text-sm"></i><span>Error de comunicación con el servidor</span>`;
    }
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = `<i class="fa-solid fa-right-to-bracket"></i><span>Ingresar al Sistema</span>`;
    }
  }
}

async function logoutUser() {
  try {
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  } catch (e) {
    // continuar logout local si falla la red
  }
  setAuthToken(null);
  currentUser = null;
  currentEmployees = [];
  currentDevices = [];
  currentShifts = [];
  currentRawLogs = [];
  if (dashboardIntervalId) {
    clearInterval(dashboardIntervalId);
    dashboardIntervalId = null;
  }

  // Vaciar tablas del DOM para que ningún dato quede expuesto en memoria
  const dashTable = document.getElementById("dash-recent-punches-table");
  if (dashTable) dashTable.innerHTML = "";
  const empTable = document.getElementById("employees-table-body");
  if (empTable) empTable.innerHTML = "";
  const rawTable = document.getElementById("raw-logs-table-body");
  if (rawTable) rawTable.innerHTML = "";
  const attTable = document.getElementById("attendance-processed-table-body");
  if (attTable) attTable.innerHTML = "";
  const usersTable = document.getElementById("users-table-body");
  if (usersTable) usersTable.innerHTML = "";
  const repTbody = document.getElementById("report-preview-tbody");
  if (repTbody) repTbody.innerHTML = "";

  // Restaurar visibilidad de botones de pestañas
  document.querySelectorAll(".tab-btn[data-tab]").forEach(btn => btn.classList.remove("hidden"));

  showLoginScreen("Sesión cerrada exitosamente.", "info");
  showToast("Sesión cerrada", "info");
}

async function fetchWithAuth(url, options = {}) {
  options.headers = options.headers || {};
  options.credentials = "same-origin";

  let res = await fetch(url, options);

  // Si no está autorizado (401), bloquear interfaz y forzar pantalla de login
  if (res.status === 401) {
    setAuthToken(null);
    currentUser = null;
    showLoginScreen("Tu sesión ha expirado o es inválida. Por favor ingresa tus credenciales.", "error");
  }
  return res;
}

// =========================================================================
// INITIALIZATION
// =========================================================================
let dashboardIntervalId = null;

document.addEventListener("DOMContentLoaded", async () => {
  initDateDefaults();
  applyPublicBranding();
  const isAuth = await checkAuthSession();
  if (isAuth) {
    loadInitialData();
  }

  const searchInput = document.getElementById("raw-filter-search");
  if (searchInput) {
    searchInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") loadRawLogs();
    });
  }

  // Accesibilidad y ergonomía de ventanas modales: Cierre con Escape
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const openModals = document.querySelectorAll(".fixed.inset-0:not(.hidden)");
      openModals.forEach(m => {
        if (m.id && m.id !== "login-screen") {
          closeModal(m.id);
        }
      });
    }
  });

  // Cierre amigable al hacer clic fuera del contenido del modal (backdrop)
  document.addEventListener("click", (e) => {
    if (e.target && e.target.classList && e.target.classList.contains("fixed") && e.target.classList.contains("inset-0") && e.target.id && e.target.id !== "login-screen") {
      closeModal(e.target.id);
    }
  });
});

function loadInitialData() {
  refreshAppVersion();
  applyWritePermissions();
  const isAdmin = currentUser?.role === 'admin';
  const allowed = (currentUser?.allowed_modules || 'all').split(',').map(m => m.trim().toLowerCase());
  const hasModule = (mod) => !currentUser || isAdmin || allowed.includes('all') || allowed.includes(mod.toLowerCase());

  loadDepartments();
  if (hasModule('dashboard')) {
    loadDashboardStats();
    loadRecentPunches();
  }
  if (hasModule('devices')) loadDevices();
  if (hasModule('employees')) loadEmployees();
  if (hasModule('shifts')) loadShifts();
  if (hasModule('raw_logs')) loadRawLogs();
  if (hasModule('attendance')) loadAttendanceList();
  if (hasModule('system')) {
    loadAuditLogs();
    if (isAdmin) loadPanelUsers();
  }

  if (dashboardIntervalId) clearInterval(dashboardIntervalId);
  dashboardIntervalId = setInterval(() => {
    if (getAuthToken() && hasModule('dashboard')) {
      loadDashboardStats();
    }
  }, 30000);
}

// Set default date range: current month for calculations, full year for raw logs
function initDateDefaults() {
  const now = new Date();
  const firstDay = new Date(now.getFullYear(), now.getMonth(), 1).toISOString().split('T')[0];
  const firstDayOfYear = `${now.getFullYear()}-01-01`;
  const today = now.toISOString().split('T')[0];

  ['calc-start-date', 'report-start-date'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.value = firstDay;
  });

  const rawStart = document.getElementById('raw-filter-start');
  if (rawStart) rawStart.value = firstDayOfYear;

  ['calc-end-date', 'report-end-date', 'raw-filter-end', 'assign-shift-from'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.value = today;
  });
}

// Tab Switching
function switchTab(tabName) {
  document.querySelectorAll(".tab-content").forEach(el => el.classList.add("hidden"));
  document.querySelectorAll(".tab-btn").forEach(el => {
    el.classList.remove("text-zkblue-600", "bg-sky-50");
    el.classList.add("text-slate-600");
  });

  const targetTab = document.getElementById(`tab-${tabName}`);
  if (targetTab) targetTab.classList.remove("hidden");

  const activeBtn = document.querySelector(`.tab-btn[data-tab="${tabName}"]`);
  if (activeBtn) {
    activeBtn.classList.remove("text-slate-600");
    activeBtn.classList.add("text-zkblue-600", "bg-sky-50");
  }

  // Refresh specific tab data
  if (tabName === 'dashboard') { loadDashboardStats(); loadRecentPunches(); }
  if (tabName === 'devices') loadDevices();
  if (tabName === 'employees') loadEmployees();
  if (tabName === 'shifts') loadShifts();
  if (tabName === 'holidays') loadHolidays();
  if (tabName === 'raw_logs') { populateEmployeeDropdowns(); loadRawLogs(); }
  if (tabName === 'attendance') { loadAttendanceList(); loadLeaves(); loadPayrollPeriods(); }
  if (tabName === 'reports') { onReportDepartmentChange(); }
  if (tabName === 'users') loadPanelUsers();
  if (tabName === 'settings') loadCompanySettingsForm();
  if (tabName === 'system') {
    loadAuditLogs();
    loadBackupSettings();
    loadBackupHistory();
    loadBackupFiles();
    if (currentUser && currentUser.role === 'admin') {
      loadPanelUsers();
    }
  }
}

// =========================================================================
// RBAC & MODULAR PERMISSION ENGINE
// =========================================================================
function escapeHtml(text) {
  if (text === null || text === undefined) return '';
  return String(text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

// Argumento seguro para atributos onclick="fn(...)": JSON (literal JS válido) escapado para HTML
function jsArg(value) {
  return escapeHtml(JSON.stringify(value === undefined ? null : value));
}

function applyRoleAndModulePermissions(user) {
  if (!user) return;
  const isAdmin = user.role === 'admin';
  const allowed = (user.allowed_modules || 'all').split(',').map(m => m.trim().toLowerCase());
  const hasModule = (mod) => isAdmin || allowed.includes('all') || allowed.includes(mod.toLowerCase());

  // Show / hide tab navigation buttons based on permissions
  const tabBtns = document.querySelectorAll('.tab-btn[data-tab]');
  let firstVisibleTab = null;
  let activeTabIsAllowed = false;
  const currentActiveBtn = document.querySelector('.tab-btn.active');
  const currentActiveTab = currentActiveBtn ? currentActiveBtn.getAttribute('data-tab') : 'dashboard';

  tabBtns.forEach(btn => {
    const tab = btn.getAttribute('data-tab');
    let isAllowed = false;
    if (tab === 'users' || tab === 'settings') {
      isAllowed = isAdmin;
    } else if (tab === 'holidays') {
      isAllowed = hasModule('shifts') || hasModule('holidays');
    } else {
      isAllowed = hasModule(tab);
    }

    if (isAllowed) {
      btn.classList.remove('hidden');
      if (!firstVisibleTab) firstVisibleTab = tab;
      if (tab === currentActiveTab) activeTabIsAllowed = true;
    } else {
      btn.classList.add('hidden');
    }
  });

  // Switch to first allowed tab if current active tab is forbidden
  if (!activeTabIsAllowed && firstVisibleTab) {
    switchTab(firstVisibleTab);
  }

  // System sub-panels: user management is admin-only
  const usersPanel = document.getElementById('users-management-panel');
  if (usersPanel) {
    if (isAdmin) {
      usersPanel.classList.remove('hidden');
    } else {
      usersPanel.classList.add('hidden');
    }
  }
}

// =========================================================================
// GESTIÓN DE USUARIOS DEL PANEL (CRUD RBAC)
// =========================================================================
async function loadPanelUsers() {
  const tbody = document.getElementById('users-table-body');
  if (!tbody) return;
  tbody.innerHTML = `<tr><td colspan="6" class="text-center py-6 text-slate-400"><i class="fa-solid fa-spinner fa-spin mr-2"></i>Cargando usuarios del panel...</td></tr>`;

  try {
    const res = await fetchWithAuth('/api/auth/users');
    if (!res.ok) {
      if (res.status === 403) {
        tbody.innerHTML = `<tr><td colspan="6" class="text-center py-4 text-amber-600 font-medium">Solo administradores tienen acceso a la gestión de usuarios.</td></tr>`;
        return;
      }
      throw new Error(`Error ${res.status}`);
    }
    const users = await res.json();
    if (!users.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="text-center py-6 text-slate-400">No hay usuarios registrados.</td></tr>`;
      return;
    }

    const moduleDefs = {
      'dashboard': { label: 'Dashboard', icon: 'fa-chart-pie', color: 'bg-sky-50 text-sky-700 border-sky-200' },
      'devices': { label: 'Terminales', icon: 'fa-network-wired', color: 'bg-indigo-50 text-indigo-700 border-indigo-200' },
      'employees': { label: 'Empleados', icon: 'fa-users', color: 'bg-emerald-50 text-emerald-700 border-emerald-200' },
      'shifts': { label: 'Turnos', icon: 'fa-clock', color: 'bg-amber-50 text-amber-700 border-amber-200' },
      'raw_logs': { label: 'Marcaciones', icon: 'fa-list-check', color: 'bg-purple-50 text-purple-700 border-purple-200' },
      'attendance': { label: 'Asistencia', icon: 'fa-calculator', color: 'bg-teal-50 text-teal-700 border-teal-200' },
      'reports': { label: 'Reportes', icon: 'fa-file-invoice', color: 'bg-blue-50 text-blue-700 border-blue-200' },
      'system': { label: 'Sistema', icon: 'fa-shield-halved', color: 'bg-slate-100 text-slate-700 border-slate-300' }
    };

    tbody.innerHTML = users.map(u => {
      const isAdmin = u.role === 'admin';
      const roleBadge = isAdmin
        ? `<span class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-purple-100 text-purple-800 border border-purple-200"><i class="fa-solid fa-crown text-[10px]"></i> Administrador</span>`
        : `<span class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-slate-100 text-slate-700 border border-slate-300"><i class="fa-solid fa-user text-[10px]"></i> Operador</span>`;

      let modulesHtml = '';
      if (isAdmin || (u.allowed_modules || '').toLowerCase() === 'all') {
        modulesHtml = `<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200"><i class="fa-solid fa-unlock-keyhole text-[10px]"></i> Acceso Total (Todos los Módulos)</span>`;
      } else {
        const rawList = (u.allowed_modules || '').split(',').map(m => m.trim().toLowerCase()).filter(Boolean);
        if (rawList.length === 0) {
          modulesHtml = `<span class="text-slate-400 italic text-[11px]">Ningún módulo asignado</span>`;
        } else {
          modulesHtml = `<div class="flex flex-wrap gap-1">` + rawList.map(mod => {
            const def = moduleDefs[mod] || { label: mod, icon: 'fa-circle-check', color: 'bg-slate-50 text-slate-700 border-slate-200' };
            return `<span class="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-medium border ${def.color}"><i class="fa-solid ${def.icon} text-[9px]"></i> ${def.label}</span>`;
          }).join('') + `</div>`;
        }
      }

      const statusBadge = u.is_active
        ? `<span class="inline-flex items-center gap-1 text-emerald-600 font-semibold text-xs"><i class="fa-solid fa-circle-check"></i> Activo</span>`
        : `<span class="inline-flex items-center gap-1 text-rose-500 font-semibold text-xs"><i class="fa-solid fa-circle-xmark"></i> Inactivo</span>`;

      const isCurrentLoggedIn = currentUser && currentUser.id === u.id;
      const isSuperAdmin = u.username === 'admin';

      const toggleActionBtn = isSuperAdmin
        ? `<span class="text-slate-300 text-[11px]" title="Cuenta principal del sistema">—</span>`
        : `<button onclick="toggleUserStatus(${u.id}, ${!u.is_active})" class="text-xs px-2 py-1 rounded font-medium ${u.is_active ? 'text-rose-600 hover:bg-rose-50' : 'text-emerald-600 hover:bg-emerald-50'} transition" title="${u.is_active ? 'Desactivar acceso' : 'Activar acceso'}">
            <i class="fa-solid ${u.is_active ? 'fa-ban' : 'fa-check'}"></i> ${u.is_active ? 'Desactivar' : 'Activar'}
           </button>`;

      return `
        <tr class="hover:bg-slate-50/80 transition">
          <td class="py-3 px-4 font-bold text-slate-800 flex items-center gap-2">
            <div class="w-7 h-7 rounded-full ${isAdmin ? 'bg-purple-600' : 'bg-slate-700'} text-white flex items-center justify-center font-bold text-xs shadow-sm">
              ${escapeHtml((u.username || 'U')[0].toUpperCase())}
            </div>
            <div>
              <div class="font-mono text-xs">${escapeHtml(u.username)}</div>
              ${isCurrentLoggedIn ? '<span class="text-[10px] text-zkblue-600 font-semibold">(Sesión actual)</span>' : ''}
            </div>
          </td>
          <td class="py-3 px-4">
            <div class="font-medium text-slate-800">${escapeHtml(u.full_name || '—')}</div>
            <div class="text-[11px] text-slate-400 font-mono">${escapeHtml(u.email || 'Sin correo')}</div>
          </td>
          <td class="py-3 px-4">${roleBadge}</td>
          <td class="py-3 px-4 max-w-xs">${modulesHtml}</td>
          <td class="py-3 px-4">${statusBadge}</td>
          <td class="py-3 px-4 text-center">
            <div class="inline-flex items-center gap-1">
              <button onclick="openEditUserModal(${jsArg(u)})" class="px-2 py-1 text-xs font-semibold text-zkblue-600 hover:bg-sky-50 rounded transition flex items-center gap-1" title="Editar permisos y datos">
                <i class="fa-solid fa-pen-to-square"></i> Editar
              </button>
              ${toggleActionBtn}
            </div>
          </td>
        </tr>
      `;
    }).join('');
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="6" class="text-center py-4 text-rose-500 font-medium">Error al cargar usuarios: ${escapeHtml(err.message)}</td></tr>`;
  }
}

function openCreateUserModal() {
  document.getElementById('user-modal-title').innerHTML = `<i class="fa-solid fa-user-plus text-zkblue-400"></i> Registrar Nuevo Usuario`;
  document.getElementById('user-form-id').value = '';
  
  const uInput = document.getElementById('user-form-username');
  uInput.value = '';
  uInput.readOnly = false;
  uInput.classList.remove('bg-slate-100', 'cursor-not-allowed');

  document.getElementById('user-form-fullname').value = '';
  document.getElementById('user-form-email').value = '';
  
  const pwdInput = document.getElementById('user-form-password');
  pwdInput.value = '';
  pwdInput.required = true;
  document.getElementById('user-password-required-mark').classList.remove('hidden');
  document.getElementById('user-password-hint').classList.add('hidden');

  document.getElementById('user-form-role').value = 'supervisor';
  selectAllModules(false);
  // Por defecto, preseleccionar dashboard y asistencia para un operador
  ['dashboard', 'attendance'].forEach(mod => {
    const cb = document.querySelector(`input[name="module_perm"][value="${mod}"]`);
    if (cb) cb.checked = true;
  });

  onUserRoleChange();
  openModal('user-modal');
}

function openEditUserModal(user) {
  document.getElementById('user-modal-title').innerHTML = `<i class="fa-solid fa-user-pen text-amber-400"></i> Editar Usuario & Permisos: ${escapeHtml(user.username)}`;
  document.getElementById('user-form-id').value = user.id;

  const uInput = document.getElementById('user-form-username');
  uInput.value = user.username;
  uInput.readOnly = true;
  uInput.classList.add('bg-slate-100', 'cursor-not-allowed');

  document.getElementById('user-form-fullname').value = user.full_name || '';
  document.getElementById('user-form-email').value = user.email || '';

  const pwdInput = document.getElementById('user-form-password');
  pwdInput.value = '';
  pwdInput.required = false;
  document.getElementById('user-password-required-mark').classList.add('hidden');
  document.getElementById('user-password-hint').classList.remove('hidden');

  document.getElementById('user-form-role').value = user.role || 'operator';

  const rawMods = (user.allowed_modules || '').split(',').map(m => m.trim().toLowerCase());
  const hasAll = rawMods.includes('all') || user.role === 'admin';

  document.querySelectorAll('input[name="module_perm"]').forEach(cb => {
    cb.checked = hasAll || rawMods.includes(cb.value.toLowerCase());
  });

  onUserRoleChange();
  openModal('user-modal');
}

function onUserRoleChange() {
  const role = document.getElementById('user-form-role').value;
  const adminNotice = document.getElementById('admin-role-notice');
  const quickBtns = document.getElementById('module-quick-buttons');

  if (role === 'admin') {
    if (adminNotice) adminNotice.classList.remove('hidden');
    if (quickBtns) quickBtns.classList.add('hidden');
    document.querySelectorAll('input[name="module_perm"]').forEach(cb => {
      cb.checked = true;
      cb.disabled = true;
    });
  } else {
    if (adminNotice) adminNotice.classList.add('hidden');
    if (quickBtns) quickBtns.classList.remove('hidden');
    document.querySelectorAll('input[name="module_perm"]').forEach(cb => {
      cb.disabled = false;
    });
  }
}

function selectAllModules(checkAll) {
  document.querySelectorAll('input[name="module_perm"]').forEach(cb => {
    if (!cb.disabled) cb.checked = checkAll;
  });
}

async function submitUserForm(e) {
  e.preventDefault();
  const userId = document.getElementById('user-form-id').value;
  const username = document.getElementById('user-form-username').value.trim();
  const fullName = document.getElementById('user-form-fullname').value.trim();
  const email = document.getElementById('user-form-email').value.trim() || null;
  const password = document.getElementById('user-form-password').value;
  const role = document.getElementById('user-form-role').value;

  let allowedModules = 'all';
  if (role === 'user') {
    const checked = Array.from(document.querySelectorAll('input[name="module_perm"]:checked')).map(cb => cb.value);
    if (checked.length === 0) {
      showToast('Por favor selecciona al menos un módulo permitido para este usuario.', 'error');
      return;
    }
    allowedModules = checked.join(',');
  }

  const btn = document.getElementById('btn-save-user');
  const oldText = btn ? btn.innerHTML : '';
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = `<i class="fa-solid fa-spinner fa-spin"></i> Guardando...`;
  }

  try {
    let res;
    if (userId) {
      // EDITAR
      const payload = {
        full_name: fullName,
        email: email,
        role: role,
        allowed_modules: allowedModules
      };
      if (password) payload.password = password;

      res = await fetchWithAuth(`/api/auth/users/${userId}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
    } else {
      // CREAR
      if (!password) {
        showToast('La contraseña es obligatoria al crear un usuario.', 'error');
        if (btn) { btn.disabled = false; btn.innerHTML = oldText; }
        return;
      }
      const payload = {
        username: username,
        full_name: fullName,
        email: email,
        password: password,
        role: role,
        allowed_modules: allowedModules,
        is_active: true
      };

      res = await fetchWithAuth('/api/auth/users', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
    }

    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Error al guardar usuario');
    }

    const saved = await res.json();
    showToast(userId ? `Usuario '${saved.username}' actualizado exitosamente.` : `Usuario '${saved.username}' creado exitosamente.`, 'success');
    closeModal('user-modal');
    loadPanelUsers();

    if (currentUser && currentUser.id === saved.id) {
      currentUser = saved;
      updateUserNavbar(saved);
      applyRoleAndModulePermissions(saved);
    }
  } catch (err) {
    showToast(err.message, 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = oldText;
    }
  }
}

async function toggleUserStatus(userId, newActive) {
  const actionText = newActive ? 'activar' : 'desactivar';
  if (!confirm(`¿Confirmas que deseas ${actionText} el acceso para este usuario?`)) return;

  try {
    const res = await fetchWithAuth(`/api/auth/users/${userId}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ is_active: newActive })
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `Error al ${actionText} usuario`);
    }
    showToast(`Usuario ${newActive ? 'activado' : 'desactivado'} correctamente.`, 'success');
    loadPanelUsers();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

// Toast Notifications
function showToast(message, type = "success") {
  const banner = document.getElementById("toast-banner");
  const msgEl = document.getElementById("toast-message");
  const icon = document.getElementById("toast-icon");
  const box = document.getElementById("toast-box");

  msgEl.textContent = message;
  if (type === "success") {
    icon.className = "fa-solid fa-circle-check text-emerald-400 text-lg";
    box.className = "flex items-center gap-3 px-4 py-3 rounded-lg shadow-xl text-sm font-medium border text-white bg-slate-900 border-slate-700";
  } else if (type === "error") {
    icon.className = "fa-solid fa-circle-xmark text-rose-400 text-lg";
    box.className = "flex items-center gap-3 px-4 py-3 rounded-lg shadow-xl text-sm font-medium border text-white bg-slate-900 border-rose-800";
  } else {
    icon.className = "fa-solid fa-circle-info text-sky-400 text-lg";
    box.className = "flex items-center gap-3 px-4 py-3 rounded-lg shadow-xl text-sm font-medium border text-white bg-slate-900 border-sky-800";
  }

  banner.classList.remove("translate-y-20", "opacity-0", "pointer-events-none");
  setTimeout(() => {
    banner.classList.add("translate-y-20", "opacity-0", "pointer-events-none");
  }, 4000);
}

function openModal(id) {
  const el = document.getElementById(id);
  if (!el) return;
  el.classList.remove("hidden");
  el.classList.add("flex");
}

function closeModal(id) {
  const el = document.getElementById(id);
  if (!el) return;
  el.classList.add("hidden");
  el.classList.remove("flex");
}

// =========================================================================
// METRIC SUMMARY CARD ARCHITECTURE (Glassmorphism & Native Dark Mode)
// =========================================================================

/**
 * Design Tokens centralizados para variantes de métricas.
 * Zero-redundancy, dark mode nativo y soporte glassmorphism.
 */
const METRIC_CARD_TOKENS = {
  accents: {
    navy: {
      border: "border-l-[#001B71] dark:border-l-blue-400",
      text: "text-[#001B71] dark:text-blue-400",
      icon: "bg-[#001B71]/10 dark:bg-blue-500/20 text-[#001B71] dark:text-blue-300",
      glow: "bg-[#001B71]"
    },
    orange: {
      border: "border-l-[#EE7623] dark:border-l-[#EE7623]",
      text: "text-[#EE7623] dark:text-orange-400",
      icon: "bg-[#EE7623]/10 dark:bg-[#EE7623]/20 text-[#EE7623] dark:text-orange-300",
      glow: "bg-[#EE7623]"
    },
    emerald: {
      border: "border-l-emerald-500 dark:border-l-emerald-400",
      text: "text-emerald-600 dark:text-emerald-400",
      icon: "bg-emerald-500/10 dark:bg-emerald-500/20 text-emerald-600 dark:text-emerald-400",
      glow: "bg-emerald-500"
    },
    amber: {
      border: "border-l-amber-500 dark:border-l-amber-400",
      text: "text-amber-600 dark:text-amber-400",
      icon: "bg-amber-500/10 dark:bg-amber-500/20 text-amber-600 dark:text-amber-400",
      glow: "bg-amber-500"
    },
    rose: {
      border: "border-l-rose-500 dark:border-l-rose-400",
      text: "text-rose-600 dark:text-rose-400",
      icon: "bg-rose-500/10 dark:bg-rose-500/20 text-rose-600 dark:text-rose-400",
      glow: "bg-rose-500"
    }
  },
  trends: {
    positiveUp: {
      badge: "bg-emerald-500/10 dark:bg-emerald-500/20 text-emerald-700 dark:text-emerald-300 border-emerald-500/30",
      icon: "fa-arrow-trend-up"
    },
    negativeUp: {
      badge: "bg-rose-500/10 dark:bg-rose-500/20 text-rose-700 dark:text-rose-300 border-rose-500/30",
      icon: "fa-arrow-trend-up"
    },
    positiveDown: {
      badge: "bg-emerald-500/10 dark:bg-emerald-500/20 text-emerald-700 dark:text-emerald-300 border-emerald-500/30",
      icon: "fa-arrow-trend-down"
    },
    negativeDown: {
      badge: "bg-rose-500/10 dark:bg-rose-500/20 text-rose-700 dark:text-rose-300 border-rose-500/30",
      icon: "fa-arrow-trend-down"
    },
    neutral: {
      badge: "bg-slate-500/10 dark:bg-slate-500/20 text-slate-700 dark:text-slate-300 border-slate-500/30",
      icon: "fa-minus"
    }
  },
  shell: "relative overflow-hidden rounded-2xl p-5 2xl:p-6 backdrop-blur-xl bg-white/75 dark:bg-slate-900/75 border border-white/40 dark:border-slate-800/80 shadow-lg shadow-slate-900/5 dark:shadow-black/40 border-l-4 hover:shadow-2xl hover:-translate-y-0.5 transition-all duration-300 flex flex-col justify-between group"
};

/**
 * Servicio de lógica pura para cómputo de métricas y variaciones porcentuales.
 */
class MetricCalculationService {
  static calculateGrowth(current, previous, opts = {}) {
    const { sentiment = "positive", label = "vs. período anterior" } = opts;
    if (!previous || previous === 0) {
      return { growth: current > 0 ? "+100%" : "0.0%", direction: current > 0 ? "up" : "neutral", sentiment, label };
    }
    const diff = current - previous;
    const pct = ((diff / previous) * 100).toFixed(1);
    if (diff > 0) return { growth: `+${pct}%`, direction: "up", sentiment, label };
    if (diff < 0) return { growth: `${pct}%`, direction: "down", sentiment, label };
    return { growth: "0.0%", direction: "neutral", sentiment, label };
  }

  static processDashboardStats(raw) {
    const total = Number(raw.total_employees) || 0;
    const present = Number(raw.today_present) || 0;
    const late = Number(raw.today_late) || 0;
    const absent = Number(raw.today_absent) || 0;

    const presenceRateVal = total > 0 ? ((present / total) * 100).toFixed(1) : "0.0";
    const lateRateVal = total > 0 ? ((late / total) * 100).toFixed(1) : "0.0";
    const absentRateVal = total > 0 ? ((absent / total) * 100).toFixed(1) : "0.0";

    return {
      raw,
      totalEmployees: total,
      todayPresent: present,
      todayLate: late,
      todayAbsent: absent,
      presenceRate: {
        growth: `${presenceRateVal}%`,
        direction: present > 0 ? "up" : "neutral",
        sentiment: "positive",
        label: "asistencia en turno"
      },
      lateRate: {
        growth: `${lateRateVal}%`,
        direction: late > 0 ? "up" : "neutral",
        sentiment: "negative",
        label: "tasa de atrasos"
      },
      absentRate: {
        growth: `${absentRateVal}%`,
        direction: absent > 0 ? "up" : "neutral",
        sentiment: "negative",
        label: "tasa de ausencias"
      },
      staffGrowth: {
        growth: total > 0 ? "Activo" : "0",
        direction: "up",
        sentiment: "positive",
        label: "en planilla vigente"
      },
      lastSyncFormatted: raw.last_sync ? String(raw.last_sync).replace("T", " ").split(".")[0] : "--"
    };
  }
}

/**
 * Presenter puro para renderizar y actualizar tarjetas de métricas en el DOM.
 */
class MetricCardPresenter {
  static resolveTrend(direction, sentiment) {
    if (direction === "up") {
      return sentiment === "negative" ? METRIC_CARD_TOKENS.trends.negativeUp : METRIC_CARD_TOKENS.trends.positiveUp;
    }
    if (direction === "down") {
      return sentiment === "negative" ? METRIC_CARD_TOKENS.trends.positiveDown : METRIC_CARD_TOKENS.trends.negativeDown;
    }
    return METRIC_CARD_TOKENS.trends.neutral;
  }

  static render(opts) {
    const {
      id,
      title,
      value = "0",
      growth = null,
      growthId = "",
      icon = "fa-solid fa-chart-line",
      accent = "navy",
      subtitle = "",
      cardId = "",
      extraClasses = ""
    } = opts;

    const ac = METRIC_CARD_TOKENS.accents[accent] || METRIC_CARD_TOKENS.accents.navy;
    const trend = growth ? this.resolveTrend(growth.direction, growth.sentiment) : null;
    const cardAttr = cardId ? `id="${escapeHtml(cardId)}"` : "";
    const growthAttr = growthId ? `id="${escapeHtml(growthId)}"` : "";

    return `
      <div ${cardAttr}
           class="${METRIC_CARD_TOKENS.shell} ${ac.border} ${escapeHtml(extraClasses)}"
           role="region"
           aria-label="${escapeHtml(title)}">
        <div class="absolute -right-8 -top-8 w-28 h-28 rounded-full ${ac.glow} opacity-10 dark:opacity-25 blur-2xl pointer-events-none transition-opacity duration-300 group-hover:opacity-20 dark:group-hover:opacity-40"></div>
        <div class="relative z-10">
          <div class="flex items-center justify-between gap-3">
            <span class="text-[11px] font-bold text-slate-500 dark:text-slate-400 uppercase tracking-wider block truncate" title="${escapeHtml(title)}">
              ${escapeHtml(title)}
            </span>
            <div class="w-10 h-10 rounded-xl ${ac.icon} flex items-center justify-center text-lg shadow-xs shrink-0 backdrop-blur-sm group-hover:scale-110 transition-transform duration-200">
              <i class="${escapeHtml(icon)}"></i>
            </div>
          </div>
          <div class="mt-2.5 flex items-baseline justify-between gap-2 flex-wrap">
            <h3 id="${escapeHtml(id)}" class="text-3xl 2xl:text-4xl font-black ${ac.text} tracking-tight font-sans">
              ${escapeHtml(value)}
            </h3>
            ${growth && trend ? `
            <span ${growthAttr}
                  class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-bold border backdrop-blur-sm ${trend.badge} shadow-xs transition duration-200"
                  title="Crecimiento: ${escapeHtml(growth.growth)} ${escapeHtml(growth.label)}">
              <i class="fa-solid ${trend.icon} text-[10px]"></i>
              <span>${escapeHtml(growth.growth)}</span>
            </span>` : ""}
          </div>
          ${growth?.label ? `
          <div class="mt-1 flex items-center gap-1.5 text-[11px] text-slate-400 dark:text-slate-500 font-medium">
            <span>${escapeHtml(growth.label)}</span>
          </div>` : ""}
        </div>
        ${subtitle ? `
        <div class="relative z-10 mt-3.5 pt-3 border-t border-slate-100/80 dark:border-slate-800/80 flex items-center gap-2 text-xs text-slate-500 dark:text-slate-400 font-medium">
          <i class="fa-solid fa-circle-info text-[10px] text-slate-400 dark:text-slate-500 shrink-0"></i>
          <span class="truncate" title="${escapeHtml(subtitle)}">${escapeHtml(subtitle)}</span>
        </div>` : ""}
      </div>
    `;
  }

  static update(valueId, newValue, growthId = null, growthResult = null) {
    const valEl = document.getElementById(valueId);
    if (valEl) valEl.textContent = String(newValue);

    if (growthId && growthResult) {
      const growthEl = document.getElementById(growthId);
      if (growthEl) {
        const trend = this.resolveTrend(growthResult.direction, growthResult.sentiment);
        growthEl.className = `inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-bold border backdrop-blur-sm ${trend.badge} shadow-xs transition duration-200`;
        growthEl.innerHTML = `<i class="fa-solid ${trend.icon} text-[10px]"></i> <span>${escapeHtml(growthResult.growth)}</span>`;
      }
    }
  }
}

/**
 * Custom Hook / Manager desacoplado para telemetría de métricas.
 */
function useMetricsService(config = {}) {
  const {
    endpoint = "/api/system/stats",
    pollInterval = 30000,
    onData = null,
    onError = null
  } = config;

  let state = { isLoading: false, data: null, error: null, lastUpdated: null };
  const subscribers = new Set();
  if (typeof onData === "function") subscribers.add(onData);
  let timer = null;

  function notify() {
    subscribers.forEach(cb => { try { cb(state); } catch (e) { console.error(e); } });
  }

  async function fetchNow() {
    state.isLoading = true;
    notify();
    try {
      const res = await fetchWithAuth(endpoint);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const raw = await res.json();
      const processed = MetricCalculationService.processDashboardStats(raw);
      state = { isLoading: false, data: processed, error: null, lastUpdated: new Date() };
      notify();
      return processed;
    } catch (err) {
      state.isLoading = false;
      state.error = err;
      notify();
      if (typeof onError === "function") onError(err);
      throw err;
    }
  }

  function start() {
    fetchNow().catch(() => {});
    if (pollInterval > 0 && !timer) {
      timer = setInterval(() => { fetchNow().catch(() => {}); }, pollInterval);
    }
  }

  function stop() {
    if (timer) { clearInterval(timer); timer = null; }
  }

  return { fetch: fetchNow, start, stop, subscribe: (fn) => { subscribers.add(fn); return () => subscribers.delete(fn); }, getState: () => state };
}

// Helpers globales para compatibilidad y consumo directo
function createMetricCardHtml(opts) {
  const growthObj = opts.growth ? {
    growth: opts.growth,
    direction: opts.growthDirection || "up",
    sentiment: opts.growthSentiment || "positive",
    label: opts.growthLabel || ""
  } : null;
  return MetricCardPresenter.render({ ...opts, growth: growthObj });
}

function updateMetricCard(valueId, newValue, growthOpts = null) {
  if (growthOpts && growthOpts.growth) {
    MetricCardPresenter.update(valueId, newValue, growthOpts.growthId, {
      growth: growthOpts.growth,
      direction: growthOpts.direction || "up",
      sentiment: growthOpts.sentiment || "positive",
      label: growthOpts.label || ""
    });
  } else {
    MetricCardPresenter.update(valueId, newValue, growthOpts ? growthOpts.growthId : null, null);
  }
}

// Exposición en window para pruebas y consumo modular
window.MetricCalculationService = MetricCalculationService;
window.MetricCardPresenter = MetricCardPresenter;
window.useMetricsService = useMetricsService;
window.createMetricCardHtml = createMetricCardHtml;
window.updateMetricCard = updateMetricCard;

// =========================================================================
// DASHBOARD
// =========================================================================
async function loadDashboardStats() {
  try {
    const res = await fetchWithAuth("/api/system/stats");
    if (!res.ok) return;
    const data = await res.json();

    const totalEmp = data.total_employees || 0;
    const presentCount = data.today_present || 0;
    const lateCount = data.today_late || 0;
    const absentCount = data.today_absent || 0;

    const presenceRate = totalEmp > 0 ? ((presentCount / totalEmp) * 100).toFixed(1) + "%" : "0.0%";
    const lateRate = totalEmp > 0 ? ((lateCount / totalEmp) * 100).toFixed(1) + "%" : "0.0%";
    const absentRate = totalEmp > 0 ? ((absentCount / totalEmp) * 100).toFixed(1) + "%" : "0.0%";

    // Actualización con soporte de crecimiento y variación porcentual
    updateMetricCard("stat-total-employees", totalEmp, {
      growthId: "stat-total-employees-growth",
      growth: totalEmp > 0 ? "Activo" : "0",
      direction: "up",
      sentiment: "positive",
      label: "en planilla vigente"
    });

    updateMetricCard("stat-today-present", presentCount, {
      growthId: "stat-today-present-growth",
      growth: presenceRate,
      direction: presentCount > 0 ? "up" : "neutral",
      sentiment: "positive",
      label: "asistencia en turno"
    });

    updateMetricCard("stat-today-late", lateCount, {
      growthId: "stat-today-late-growth",
      growth: lateRate,
      direction: lateCount > 0 ? "up" : "neutral",
      sentiment: "negative",
      label: "tasa de atrasos"
    });

    updateMetricCard("stat-today-absent", absentCount, {
      growthId: "stat-today-absent-growth",
      growth: absentRate,
      direction: absentCount > 0 ? "up" : "neutral",
      sentiment: "negative",
      label: "tasa de ausencias"
    });

    const elSync = document.getElementById("dash-device-last-sync");
    if (elSync) elSync.textContent = formatDateTimeClean(data.last_sync);

    if (data.primary_device) {
      const dev = data.primary_device;
      const ipEl = document.getElementById("dash-device-ip");
      if (ipEl) ipEl.textContent = dev.ip_address;

      const modelEl = document.getElementById("dash-device-model");
      if (modelEl) modelEl.textContent = dev.name ? `${dev.name}` : (dev.model || "ZKTeco SenseFace 2A");

      const portEl = document.getElementById("dash-device-port");
      if (portEl) {
        if (dev.connection_type === 'adms') {
          portEl.textContent = `${dev.port} (ADMS Push)`;
        } else {
          portEl.textContent = `${dev.port} (TCP/UDP Standalone)`;
        }
      }

      if (dev.last_sync_at && elSync) {
        elSync.textContent = formatDateTimeClean(dev.last_sync_at);
      }
    }

    const badge = document.getElementById("dash-device-status-badge");
    const quickBadge = document.getElementById("quick-device-badge");
    const quickName = document.getElementById("quick-device-name");

    if (badge) {
      if (data.online_devices > 0) {
        badge.className = "px-2.5 py-1 rounded-full text-xs font-bold bg-emerald-50 text-emerald-700 border border-emerald-200 inline-flex items-center gap-1.5 shadow-sm";
        badge.innerHTML = `<span class="w-2 h-2 rounded-full bg-emerald-500 animate-pulse"></span> En Línea / Online`;
        if (quickName) quickName.textContent = "SenseFace 2A: En Línea";
      } else {
        badge.className = "px-2.5 py-1 rounded-full text-xs font-bold bg-amber-50 text-amber-700 border border-amber-200 inline-flex items-center gap-1.5 shadow-sm";
        badge.innerHTML = `<span class="w-2 h-2 rounded-full bg-amber-500"></span> Standby / ADMS`;
        if (quickName) quickName.textContent = "SenseFace 2A: Standby";
      }
    }
  } catch (err) {
    console.error("Error loading dashboard stats:", err);
  }
}

async function loadRecentPunches() {
  try {
    const res = await fetchWithAuth("/api/raw-logs?limit=10");
    if (!res.ok) return;
    const logs = await res.json();
    const tbody = document.getElementById("dash-recent-punches-table");
    if (!tbody) return;
    if (!logs || logs.length === 0) {
      tbody.innerHTML = `
        <tr>
          <td colspan="6" class="text-center py-10">
            <div class="flex flex-col items-center justify-center text-slate-400">
              <i class="fa-solid fa-satellite-dish text-3xl mb-2 text-slate-300"></i>
              <p class="font-semibold text-sm text-slate-600">No hay marcaciones recientes registradas</p>
              <p class="text-xs text-slate-400 mt-0.5">Los eventos capturados por el SenseFace 2A se listarán aquí en tiempo real</p>
            </div>
          </td>
        </tr>`;
      return;
    }
    const ROLE_BADGES = {
      entry: { label: "Entrada", class: "bg-emerald-50 text-emerald-700 border-emerald-200/80", icon: "fa-arrow-right-to-bracket text-emerald-600" },
      exit: { label: "Salida", class: "bg-slate-100 text-slate-700 border-slate-200", icon: "fa-arrow-right-from-bracket text-slate-600" },
      break_out: { label: "Salida almuerzo", class: "bg-amber-50 text-amber-700 border-amber-200", icon: "fa-utensils text-amber-600" },
      break_in: { label: "Regreso almuerzo", class: "bg-amber-50 text-amber-700 border-amber-200", icon: "fa-mug-hot text-amber-600" },
      duplicate: { label: "Duplicada", class: "bg-slate-50 text-slate-400 border-slate-200", icon: "fa-clone text-slate-400" },
      intermediate: { label: "Intermedia", class: "bg-sky-50 text-sky-700 border-sky-200", icon: "fa-ellipsis text-sky-600" },
      outside: { label: "Fuera de jornada", class: "bg-rose-50 text-rose-700 border-rose-200", icon: "fa-circle-exclamation text-rose-600" },
      pending: { label: "Sin calcular", class: "bg-slate-50 text-slate-500 border-slate-200", icon: "fa-hourglass-half text-slate-400" }
    };

    const stateConfig = {
      0: { label: "Entrada", class: "bg-emerald-50 text-emerald-700 border-emerald-200/80", icon: "fa-arrow-right-to-bracket text-emerald-600" },
      1: { label: "Salida", class: "bg-slate-100 text-slate-700 border-slate-200", icon: "fa-arrow-right-from-bracket text-slate-600" },
      2: { label: "Salida Break", class: "bg-amber-50 text-amber-700 border-amber-200", icon: "fa-utensils text-amber-600" },
      3: { label: "Entrada Break", class: "bg-amber-50 text-amber-700 border-amber-200", icon: "fa-mug-hot text-amber-600" },
      4: { label: "Extra In", class: "bg-purple-50 text-purple-700 border-purple-200", icon: "fa-bolt text-purple-600" },
      5: { label: "Extra Out", class: "bg-purple-50 text-purple-700 border-purple-200", icon: "fa-bolt text-purple-600" }
    };

    const verifyConfig = {
      15: { label: "Rostro (SenseFace)", icon: "fa-solid fa-face-smile text-[#EE7623]" },
      1: { label: "Huella Dactilar", icon: "fa-solid fa-fingerprint text-teal-600" },
      3: { label: "Clave Numérica", icon: "fa-solid fa-key text-slate-600" },
      4: { label: "Tarjeta RFID", icon: "fa-solid fa-id-card text-indigo-600" }
    };

    tbody.innerHTML = logs.map(l => {
      const fullName = l.employee ? `${l.employee.last_name}, ${l.employee.first_name}` : "Sin Asignar";
      const initials = l.employee ? `${(l.employee.first_name || "")[0] || ""}${(l.employee.last_name || "")[0] || ""}`.toUpperCase() : "?";
      const isAssigned = !!l.employee;
      const state = stateConfig[l.punch_state] || { label: `Estado ${l.punch_state}`, class: "bg-slate-100 text-slate-700 border-slate-200", icon: "fa-clock" };
      const verify = verifyConfig[l.verify_type] || { label: "Biometría", icon: "fa-solid fa-fingerprint text-slate-500" };
      const role = ROLE_BADGES[l.interpreted_role] || ROLE_BADGES.pending;
      const rawDt = l.timestamp ? String(l.timestamp).replace("T", " ").split(".")[0] : "--";
      const [datePart, timePart] = rawDt.includes(" ") ? rawDt.split(" ") : [rawDt, ""];

      return `
        <tr class="hover:bg-slate-50/80 transition duration-150 border-b border-slate-100 last:border-0">
          <td class="py-3 px-4 whitespace-nowrap">
            <div class="flex items-center gap-2">
              <span class="font-mono font-bold text-sm text-slate-800">${escapeHtml(timePart || rawDt)}</span>
              <span class="text-[11px] text-slate-400 font-mono">${escapeHtml(datePart)}</span>
            </div>
          </td>
          <td class="py-3 px-4">
            <div class="flex items-center gap-2.5">
              <div class="w-8 h-8 rounded-full ${isAssigned ? 'bg-[#001B71]/10 text-[#001B71]' : 'bg-slate-100 text-slate-400'} flex items-center justify-center font-bold text-xs shrink-0">
                ${escapeHtml(initials)}
              </div>
              <div>
                <span class="font-semibold text-sm text-slate-800 block">${escapeHtml(fullName)}</span>
                <span class="text-[11px] text-slate-400 font-mono">${isAssigned ? `Código: ${escapeHtml(l.employee.employee_code || l.employee.id)}` : 'No vinculado'}</span>
              </div>
            </div>
          </td>
          <td class="py-3 px-4 whitespace-nowrap">
            <span class="inline-flex items-center px-2 py-0.5 rounded font-mono text-xs font-semibold bg-slate-100 text-slate-700 border border-slate-200/70">
              ${escapeHtml(l.user_pin)}
            </span>
          </td>
          <td class="py-3 px-4 whitespace-nowrap">
            <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-bold border ${role.class}" title="Cómo se usó esta marcación en el cálculo">
              <i class="fa-solid ${role.icon}"></i>
              ${escapeHtml(l.interpreted_label || role.label)}
            </span>
            <div class="text-[10px] text-slate-400 mt-0.5" title="Etiqueta enviada por el biométrico (no se usa para calcular)">Equipo: ${escapeHtml(l.device_state_label || state.label)}</div>
          </td>
          <td class="py-3 px-4 whitespace-nowrap">
            <span class="inline-flex items-center gap-1.5 text-xs text-slate-700 font-medium">
              <i class="${verify.icon}"></i>
              ${escapeHtml(verify.label)}
            </span>
          </td>
          <td class="py-3 px-4 whitespace-nowrap">
            <span class="text-[11px] font-mono text-slate-500 bg-slate-50 px-2 py-0.5 rounded border border-slate-200/50">
              ${escapeHtml(l.source || "ADMS")}
            </span>
          </td>
        </tr>
      `;
    }).join("");
  } catch (err) {
    console.error(err);
  }
}

async function syncPunches() {
  const btns = [
    document.getElementById("btn-sync-punches-top"),
    document.getElementById("btn-sync-punches-dash"),
    document.getElementById("btn-sync-punches-raw")
  ].filter(Boolean);

  btns.forEach(b => {
    b.disabled = true;
    b.dataset.prevHtml = b.innerHTML;
    b.innerHTML = `<i class="fa-solid fa-circle-notch fa-spin"></i> <span>Buscando marcaciones...</span>`;
  });

  showToast("Consultando biométrico y base de datos por nuevas marcaciones...", "info");

  try {
    const res = await fetchWithAuth("/api/attendance/sync-punches", { method: "POST" });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Error al sincronizar marcaciones", "error");
      return;
    }

    const count = data.punches_synced || 0;
    if (count > 0) {
      showToast(`¡Éxito! Se sincronizaron e incorporaron ${count} nuevas marcaciones.`, "success");
    } else {
      showToast("Sincronización finalizada: el sistema ya tiene todas las marcaciones registradas hasta el momento.", "info");
    }

    loadRecentPunches();
    loadDashboardStats();
    if (typeof currentTab !== "undefined" && currentTab === "raw_logs") loadRawLogs();
    if (typeof currentTab !== "undefined" && currentTab === "attendance") loadAttendanceList();
  } catch (err) {
    console.error(err);
    showToast("Error de conexión al sincronizar marcaciones", "error");
  } finally {
    btns.forEach(b => {
      b.disabled = false;
      if (b.dataset.prevHtml) b.innerHTML = b.dataset.prevHtml;
    });
  }
}

// =========================================================================
// DEVICES
// =========================================================================
async function loadDevices() {
  try {
    const res = await fetchWithAuth("/api/devices");
    if (!res.ok) return;
    currentDevices = await res.json();
    renderDevicesGrid();
  } catch (err) {
    console.error(err);
  }
}

function renderDevicesGrid() {
  const container = document.getElementById("devices-grid");
  if (!currentDevices.length) {
    container.innerHTML = `<div class="col-span-3 text-center py-8 text-slate-400 bg-white rounded-xl border">No hay dispositivos registrados aún.</div>`;
    return;
  }

  container.innerHTML = currentDevices.map(d => {
    const isOnline = d.status === "online";
    const isPending = d.is_enabled === false;
    const statusClass = isPending ? "bg-amber-100 text-amber-800 border-amber-200"
      : (isOnline ? "bg-emerald-100 text-emerald-800 border-emerald-200" : "bg-rose-100 text-rose-800 border-rose-200");
    const statusText = isPending ? "PENDIENTE DE APROBAR"
      : (isOnline ? "EN LÍNEA" : (d.status === "error" ? "ERROR COMUNICACIÓN" : "DESCONECTADO"));

    return `
      <div class="bg-white rounded-xl p-5 shadow-sm border border-slate-200 flex flex-col justify-between hover:shadow-md transition">
        <div>
          <div class="flex justify-between items-start mb-3">
            <div>
              <h4 class="font-bold text-slate-800 text-base">${escapeHtml(d.name)}</h4>
              <span class="text-xs text-slate-500 font-mono">${escapeHtml(d.model)} &bull; SN: ${escapeHtml(d.serial_number || 'N/A')}</span>
            </div>
            <span class="px-2.5 py-1 rounded-full text-[10px] font-bold border ${statusClass}">${statusText}</span>
          </div>

          <div class="space-y-1.5 text-xs text-slate-600 bg-slate-50 p-3 rounded-lg border font-mono">
            <div>&bull; Dirección IP: <b>${escapeHtml(d.ip_address)}</b></div>
            <div>&bull; Puerto / CommKey: <b>${d.port}</b> / Clave: <b>${d.comm_key}</b></div>
            <div>&bull; Modo Conexión: <span class="uppercase font-semibold">${d.connection_type}</span></div>
            <div>&bull; Última Sincronización: <span>${formatDateTimeClean(d.last_sync_at)}</span></div>
          </div>
          ${d.last_error ? `<p class="mt-2 text-[11px] text-rose-600 bg-rose-50 p-2 rounded border border-rose-100"><i class="fa-solid fa-triangle-exclamation"></i> ${escapeHtml(d.last_error)}</p>` : ''}
        </div>

        ${isPending ? `<button onclick="approveDevice(${d.id})" class="mt-3 w-full bg-amber-500 hover:bg-amber-600 text-white text-xs font-bold py-2 rounded-lg flex items-center justify-center gap-1.5 transition"><i class="fa-solid fa-circle-check"></i> Aprobar equipo y aceptar sus marcaciones</button>` : ''}
        <div class="mt-4 pt-4 border-t border-slate-100 flex items-center gap-2">
          <button onclick="runDiagnostic(${d.id})" class="flex-1 bg-zkblue-600 hover:bg-zkblue-500 text-white text-xs font-semibold py-2 rounded-lg flex items-center justify-center gap-1.5 transition">
            <i class="fa-solid fa-stethoscope"></i> Diagnosticar
          </button>
          <button onclick="syncDeviceNow(${d.id})" class="flex-1 bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold py-2 rounded-lg flex items-center justify-center gap-1.5 transition">
            <i class="fa-solid fa-rotate"></i> Sincronizar
          </button>
          <button onclick="editDevice(${d.id})" class="p-2 text-slate-500 hover:text-slate-700 bg-slate-100 rounded-lg" title="Editar">
            <i class="fa-solid fa-pen-to-square"></i>
          </button>
          <button onclick="deleteDevice(${d.id})" class="p-2 text-rose-500 hover:text-rose-700 bg-rose-50 rounded-lg" title="Eliminar">
            <i class="fa-solid fa-trash-can"></i>
          </button>
        </div>
      </div>
    `;
  }).join("");
}

function openDeviceModal(editId = null) {
  document.getElementById("device-form").reset();
  document.getElementById("dev-form-id").value = editId || "";
  document.getElementById("device-modal-title").textContent = editId ? "Editar Dispositivo" : "Registrar Dispositivo ZKTeco";
  if (editId) {
    const d = currentDevices.find(x => x.id === editId);
    if (d) {
      document.getElementById("dev-form-name").value = d.name;
      document.getElementById("dev-form-ip").value = d.ip_address;
      document.getElementById("dev-form-port").value = d.port;
      document.getElementById("dev-form-commkey").value = d.comm_key;
      document.getElementById("dev-form-model").value = d.model;
    }
  }
  openModal("device-modal");
}

function editDevice(id) { openDeviceModal(id); }

async function saveDevice(e) {
  e.preventDefault();
  const id = document.getElementById("dev-form-id").value;
  const payload = {
    name: document.getElementById("dev-form-name").value,
    ip_address: document.getElementById("dev-form-ip").value,
    port: parseInt(document.getElementById("dev-form-port").value) || 4370,
    comm_key: parseInt(document.getElementById("dev-form-commkey").value) || 0,
    model: document.getElementById("dev-form-model").value || "ZKTeco SenseFace 2A"
  };

  try {
    const url = id ? `/api/devices/${id}` : "/api/devices";
    const method = id ? "PUT" : "POST";
    const res = await fetchWithAuth(url, {
      method: method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if (!res.ok) {
      const err = await res.json();
      showToast(err.detail || "Error al guardar dispositivo", "error");
      return;
    }
    showToast("Dispositivo guardado exitosamente", "success");
    closeModal("device-modal");
    loadDevices();
    loadDashboardStats();
  } catch (err) {
    showToast("Error de conexión al servidor", "error");
  }
}

async function deleteDevice(id) {
  if (!confirm("¿Deseas eliminar este dispositivo biométrico del sistema?")) return;
  try {
    const res = await fetchWithAuth(`/api/devices/${id}`, { method: "DELETE" });
    if (res.ok) {
      showToast("Dispositivo eliminado", "info");
      loadDevices();
      loadDashboardStats();
    }
  } catch (err) {
    showToast("Error al eliminar", "error");
  }
}

async function runDiagnostic(deviceId) {
  openModal("diagnostic-modal");
  document.getElementById("diag-summary-icon").className = "fa-solid fa-circle-notch fa-spin text-xl text-zkblue-600 mt-0.5";
  document.getElementById("diag-summary-title").textContent = "Diagnosticando...";
  document.getElementById("diag-summary-desc").textContent = "Enviando paquetes de prueba al SenseFace 2A...";
  document.getElementById("diag-step-ping").textContent = "Probando...";
  document.getElementById("diag-step-tcp").textContent = "Probando...";
  document.getElementById("diag-step-udp").textContent = "Probando...";
  document.getElementById("diag-step-zk").textContent = "Probando...";
  document.getElementById("diag-metadata-box").classList.add("hidden");

  try {
    const res = await fetchWithAuth(`/api/devices/${deviceId}/diagnose`, { method: "POST" });
    if (!res.ok) {
      showToast("Error en ejecución del diagnóstico", "error");
      return;
    }
    const d = await res.json();
    
    // Set steps
    document.getElementById("diag-step-ping").innerHTML = d.ping_ok ? `<span class="text-emerald-600 font-bold"><i class="fa-solid fa-check"></i> OK</span>` : `<span class="text-rose-600 font-bold"><i class="fa-solid fa-xmark"></i> Fallido</span>`;
    document.getElementById("diag-step-tcp").innerHTML = d.tcp_port_open ? `<span class="text-emerald-600 font-bold"><i class="fa-solid fa-check"></i> Abierto</span>` : `<span class="text-slate-400 font-bold">Cerrado / Bloqueado</span>`;
    document.getElementById("diag-step-udp").innerHTML = d.udp_responsive ? `<span class="text-emerald-600 font-bold"><i class="fa-solid fa-check"></i> Responde</span>` : `<span class="text-slate-400 font-bold">Sin respuesta</span>`;
    document.getElementById("diag-step-zk").innerHTML = d.zk_protocol_connected ? `<span class="text-emerald-600 font-bold"><i class="fa-solid fa-check"></i> Conectado</span>` : `<span class="text-rose-600 font-bold"><i class="fa-solid fa-xmark"></i> Fallido</span>`;

    if (d.zk_protocol_connected) {
      document.getElementById("diag-summary-icon").className = "fa-solid fa-circle-check text-2xl text-emerald-500 mt-0.5";
      document.getElementById("diag-summary-title").textContent = "Conexión 100% Operativa";
      document.getElementById("diag-summary-desc").textContent = d.message;

      document.getElementById("diag-metadata-box").classList.remove("hidden");
      document.getElementById("diag-meta-model").textContent = d.device_name || "SenseFace 2A";
      document.getElementById("diag-meta-sn").textContent = d.serial_number || "Desconocido";
      document.getElementById("diag-meta-firmware").textContent = d.firmware_version || "Verificado";
      document.getElementById("diag-meta-users").textContent = d.user_count || 0;
      document.getElementById("diag-meta-records").textContent = d.record_count || 0;
      document.getElementById("diag-meta-latency").textContent = d.latency_ms || 0;
    } else {
      document.getElementById("diag-summary-icon").className = "fa-solid fa-triangle-exclamation text-2xl text-amber-500 mt-0.5";
      document.getElementById("diag-summary-title").textContent = "Diagnóstico Incompleto";
      document.getElementById("diag-summary-desc").textContent = d.message + (d.error_details ? ` (${d.error_details})` : "");
    }

    loadDevices();
    loadDashboardStats();
  } catch (err) {
    showToast("Error de red durante el diagnóstico", "error");
  }
}

function runDiagnosticForFirstDevice() {
  if (currentDevices.length > 0) {
    runDiagnostic(currentDevices[0].id);
  } else {
    showToast("Primero registra un dispositivo", "info");
  }
}

async function syncTwoWay() {
  const btn = document.getElementById("btn-sync-two-way");
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = `<i class="fa-solid fa-circle-notch fa-spin"></i> Sincronizando Doble Vía...`;
  }
  showToast("Iniciando Sincronización Doble Vía con el SenseFace 2A...", "info");

  try {
    const res = await fetchWithAuth("/api/employees/sync-two-way", { method: "POST" });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Error en sincronización doble vía", "error");
      return;
    }
    const upCount = data.uploaded ? data.uploaded.total_active_employees : 130;
    const downCount = data.downloaded ? data.downloaded.total_employees : 130;
    const punchCount = data.downloaded ? data.downloaded.punches_synced : 0;
    showToast(`¡Doble Vía Exitosa! ${upCount} empleados sincronizados hacia el SenseFace 2A y ${downCount} actualizados en el sistema.`, "success");
    loadEmployees();
    loadDepartments();
    loadDevices();
    loadDashboardStats();
    loadRecentPunches();
    loadAttendanceList();
  } catch (err) {
    showToast("Error de conexión durante sincronización doble vía", "error");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = `<i class="fa-solid fa-arrows-split-up-and-left"></i> Sincronizar Doble Vía`;
    }
  }
}

async function syncEmployeesFromBiometric() {
  return syncTwoWay();
}

async function syncDeviceNow(deviceId) {
  if (!deviceId) return;
  const dev = currentDevices.find(d => d.id === deviceId);
  const devName = dev ? dev.name : `Dispositivo #${deviceId}`;
  showToast(`Iniciando sincronización con ${devName}...`, "info");

  try {
    const res = await fetchWithAuth(`/api/devices/${deviceId}/sync`, { method: "POST" });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      showToast(err.detail || `Error al sincronizar con ${devName}`, "error");
      loadDevices();
      return;
    }
    const result = await res.json();
    if (result.status === "error") {
      showToast(result.error_message || `Error al sincronizar con ${devName}`, "error");
      loadDevices();
      return;
    }
    const inserted = result.records_inserted || 0;
    const duplicated = result.records_duplicated || 0;
    showToast(`Sincronización con ${devName} completada: ${inserted} marcaciones nuevas incorporadas (${duplicated} existentes omitidas).`, "success");

    loadDevices();
    loadDashboardStats();
    loadRecentPunches();
    loadRawLogs();
  } catch (err) {
    showToast(`Error de red al sincronizar con ${devName}`, "error");
  }
}

function quickSyncAll() {
  return syncTwoWay();
}

async function openScanLanModal() {
  const subnet = prompt("Ingresa el prefijo de subred local para escanear (ej. 192.168.102):", "192.168.102");
  if (!subnet) return;
  showToast(`Iniciando escaneo de la subred ${subnet}.0/24 en puerto 4370...`, "info");
  try {
    const res = await fetchWithAuth(`/api/devices/scan-lan?subnet=${encodeURIComponent(subnet)}`);
    if (!res.ok) {
      showToast("Error al escanear la red local", "error");
      return;
    }
    const data = await res.json();
    if (data && data.length > 0) {
      const ips = data.map(d => d.ip).join(", ");
      showToast(`¡Terminal(es) detectada(s) con puerto 4370 abierto: ${ips}!`, "success");
    } else {
      showToast(`No se detectaron dispositivos con puerto 4370 en ${subnet}.0/24. En modo ADMS Push, configure la IP del servidor en el menú del SenseFace 2A.`, "info");
    }
  } catch (err) {
    showToast("Error al escanear la red", "error");
  }
}

// =========================================================================
// REUSABLE PAGINATION COMPONENT
// =========================================================================
function renderPaginationControls({
  controlsId,
  infoId,
  currentPage,
  totalItems,
  itemsPerPage,
  onPageChangeName,
  itemName = "elementos"
}) {
  const controlsEl = document.getElementById(controlsId);
  const infoEl = document.getElementById(infoId);
  if (!controlsEl || !infoEl) return;

  if (totalItems === 0) {
    infoEl.textContent = `Mostrando 0 de 0 ${itemName}`;
    controlsEl.innerHTML = "";
    return;
  }

  const totalPages = Math.ceil(totalItems / itemsPerPage) || 1;
  const validPage = Math.min(Math.max(currentPage, 1), totalPages);
  const startIdx = (validPage - 1) * itemsPerPage;
  const endIdx = Math.min(startIdx + itemsPerPage, totalItems);

  infoEl.textContent = `Mostrando ${startIdx + 1} a ${endIdx} de ${totalItems} ${itemName}`;

  let html = `
    <button onclick="${onPageChangeName}(${validPage - 1})" ${validPage === 1 ? 'disabled' : ''} class="px-2.5 py-1 rounded-lg border bg-white hover:bg-slate-100 disabled:opacity-40 disabled:cursor-not-allowed text-xs font-semibold text-slate-700 transition shadow-xs flex items-center gap-1">
      <i class="fa-solid fa-chevron-left text-[10px]"></i> Anterior
    </button>
  `;

  for (let p = 1; p <= totalPages; p++) {
    if (p === 1 || p === totalPages || (p >= validPage - 1 && p <= validPage + 1)) {
      html += `
        <button onclick="${onPageChangeName}(${p})" class="px-2.5 py-1 rounded-lg border text-xs font-semibold transition shadow-xs ${p === validPage ? 'bg-zkblue-600 text-white border-zkblue-600 font-bold' : 'bg-white text-slate-700 hover:bg-slate-100'}">
          ${p}
        </button>
      `;
    } else if (p === validPage - 2 || p === validPage + 2) {
      html += `<span class="px-1 text-slate-400 font-bold">...</span>`;
    }
  }

  html += `
    <button onclick="${onPageChangeName}(${validPage + 1})" ${validPage === totalPages ? 'disabled' : ''} class="px-2.5 py-1 rounded-lg border bg-white hover:bg-slate-100 disabled:opacity-40 disabled:cursor-not-allowed text-xs font-semibold text-slate-700 transition shadow-xs flex items-center gap-1">
      Siguiente <i class="fa-solid fa-chevron-right text-[10px]"></i>
    </button>
  `;

  controlsEl.innerHTML = html;
}

// =========================================================================
// EMPLEADOS
// =========================================================================
let currentEmployeePage = 1;
const EMPLOYEES_PER_PAGE = 25;
let filteredEmployeesList = [];

async function loadEmployees(keepPage = false) {
  try {
    const prevPage = currentEmployeePage;
    const res = await fetchWithAuth("/api/employees");
    if (!res.ok) return;
    currentEmployees = await res.json();
    refreshBajaBadge();
    populateEmployeeShiftFilter();
    filterEmployeesTable(keepPage ? prevPage : 1);
    populateEmployeeDropdowns();
  } catch (err) {
    console.error(err);
  }
}

// Orden de la tabla de empleados: clic en el encabezado (un clic ascendente, otro descendente)
let employeeSort = { key: "name", dir: 1 };

function _pinSortValue(pin) {
  const m = String(pin || "").match(/^(\d+)(.*)$/);
  return m ? [parseInt(m[1], 10), m[2]] : [Number.MAX_SAFE_INTEGER, String(pin || "")];
}

function _employeeSortValue(e, key) {
  switch (key) {
    case "pin": return _pinSortValue(e.biometric_pin);
    case "department": return [(e.department ? e.department.name : "\uffff").toLowerCase()];
    case "biometrics": return [(e.has_face ? 2 : 0) + (e.has_fingerprint ? 1 : 0)];
    case "status": return [e.is_active ? 0 : 1];
    case "holiday": return [e.generates_holiday_overtime ? 0 : 1];
    case "shift": return [((e.assigned_shifts && e.assigned_shifts[0]) ? e.assigned_shifts[0].name : "\uffff").toLowerCase()];
    default: return [`${e.last_name || ""} ${e.first_name || ""}`.toLowerCase()];
  }
}

function sortEmployees(key) {
  employeeSort = employeeSort.key === key ? { key, dir: -employeeSort.dir } : { key, dir: 1 };
  renderEmployeesTable();
}

function _applyEmployeeSort(list) {
  const { key, dir } = employeeSort;
  const name = e => `${e.last_name || ""} ${e.first_name || ""}`.toLowerCase();
  const sorted = [...list].sort((a, b) => {
    const va = _employeeSortValue(a, key), vb = _employeeSortValue(b, key);
    for (let i = 0; i < Math.max(va.length, vb.length); i++) {
      const x = va[i], y = vb[i];
      if (x === y) continue;
      if (typeof x === "number" && typeof y === "number") return (x - y) * dir;
      return String(x ?? "").localeCompare(String(y ?? ""), "es", { numeric: true }) * dir;
    }
    return name(a).localeCompare(name(b), "es");   // desempate estable por nombre
  });
  document.querySelectorAll("[data-sort-icon]").forEach(i => {
    const active = i.dataset.sortIcon === key;
    i.className = `fa-solid ${active ? (dir === 1 ? "fa-sort-up" : "fa-sort-down") : "fa-sort"} text-[10px] ml-0.5 ${active ? "text-zkblue-600" : "text-slate-300"}`;
  });
  return sorted;
}

function renderEmployeesTable(list) {
  if (list) filteredEmployeesList = list;
  const currentList = _applyEmployeeSort(filteredEmployeesList || currentEmployees || []);
  const tbody = document.getElementById("employees-table-body");
  if (!tbody) return;

  if (!currentList.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="text-center py-6 text-slate-400">No hay empleados registrados</td></tr>`;
    renderPaginationControls({
      controlsId: "employees-pagination-controls",
      infoId: "employees-pagination-info",
      currentPage: 1,
      totalItems: 0,
      itemsPerPage: EMPLOYEES_PER_PAGE,
      onPageChangeName: "changeEmployeePage",
      itemName: "empleados"
    });
    return;
  }

  const totalEmployees = currentList.length;
  const totalPages = Math.ceil(totalEmployees / EMPLOYEES_PER_PAGE) || 1;
  if (currentEmployeePage > totalPages) currentEmployeePage = totalPages;
  if (currentEmployeePage < 1) currentEmployeePage = 1;

  const startIdx = (currentEmployeePage - 1) * EMPLOYEES_PER_PAGE;
  const endIdx = Math.min(startIdx + EMPLOYEES_PER_PAGE, totalEmployees);
  const pagedList = currentList.slice(startIdx, endIdx);

  tbody.innerHTML = pagedList.map(e => {
    const faceBadge = e.has_face 
      ? `<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-blue-50 text-blue-700 border border-blue-200" title="Rostro registrado en SenseFace 2A"><i class="fa-solid fa-user-check text-blue-600"></i> Rostro</span>`
      : `<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] text-slate-400 bg-slate-50 border border-slate-200" title="Sin rostro registrado"><i class="fa-solid fa-user text-slate-300"></i> No rostro</span>`;

    const fingerBadge = e.has_fingerprint
      ? `<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200" title="Huella registrada en SenseFace 2A"><i class="fa-solid fa-fingerprint text-emerald-600"></i> Huella</span>`
      : `<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] text-slate-400 bg-slate-50 border border-slate-200" title="Sin huella registrada"><i class="fa-solid fa-fingerprint text-slate-300"></i> No huella</span>`;

    let shiftsHtml = '';
    if (e.assigned_shifts && e.assigned_shifts.length > 0) {
      shiftsHtml = e.assigned_shifts.map(s => `
        <span class="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-semibold ${s.is_overnight ? 'bg-indigo-50 text-indigo-700 border border-indigo-200' : 'bg-sky-50 text-sky-700 border border-sky-200'}" title="${escapeHtml(s.name)}">
          <i class="fa-solid ${s.is_overnight ? 'fa-moon' : 'fa-sun'} text-[10px]"></i> ${escapeHtml(s.name)}
        </span>
      `).join(' ');
    } else {
      shiftsHtml = `<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] text-slate-500 bg-slate-100 border border-slate-200" title="Horario estándar por defecto"><i class="fa-solid fa-clock text-[10px] text-slate-400"></i> Jornada Diurna Oficina <span class="text-[9px] text-slate-400 font-normal">(Por defecto)</span></span>`;
    }

    return `
    <tr class="hover:bg-slate-50 transition">
      <td class="py-3 px-4"><span class="font-mono text-xs font-bold px-2 py-0.5 rounded border ${/-B\d+$/.test(e.biometric_pin) ? 'bg-slate-50 text-slate-400 border-slate-200' : 'bg-sky-50 text-zkblue-700 border-sky-200'}" title="${/-B\d+$/.test(e.biometric_pin) ? 'Ficha archivada: su PIN pasó a otra persona' : 'PIN en el biométrico'}">${escapeHtml(e.biometric_pin)}</span></td>
      <td class="py-3 px-4 font-semibold text-slate-800 cursor-pointer hover:text-zkblue-600" onclick="editEmployee(${e.id})" title="Ver perfil de empleado">${escapeHtml(e.last_name)}, ${escapeHtml(e.first_name)}</td>
      <td class="py-3 px-4 text-slate-600">${e.department ? escapeHtml(e.department.name) : '<span class="text-slate-400">Sin asignar</span>'}</td>
      <td class="py-3 px-4">
        <div class="flex items-center gap-1.5 flex-wrap">${faceBadge}${fingerBadge}</div>
      </td>
      <td class="py-3 px-4">
        <span class="px-2 py-0.5 rounded text-[11px] font-semibold ${e.is_active ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-100 text-slate-500'}">
          ${e.is_active ? 'Activo' : 'Inactivo'}
        </span>
      </td>
      <td class="py-3 px-4">
        ${e.generates_holiday_overtime === true 
          ? `<button type="button" onclick="toggleEmployeeHolidayOt(${e.id}, false)" class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-bold bg-amber-50 text-amber-800 border border-amber-300 hover:bg-amber-100 transition shadow-xs cursor-pointer" title="Genera 100% en Feriados y FDS. Click para cambiar a Normal"><i class="fa-solid fa-star text-amber-500 text-[10px]"></i> 100% Feriados y FDS</button>` 
          : `<button type="button" onclick="toggleEmployeeHolidayOt(${e.id}, true)" class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-medium bg-slate-100 text-slate-600 border border-slate-200 hover:bg-slate-200 transition shadow-xs cursor-pointer" title="Cálculo base 8h normal + exceso al 100%. Click para activar 100%"><i class="fa-regular fa-clock text-slate-400 text-[10px]"></i> Normal (8h Base)</button>`}
      </td>
      <td class="py-3 px-4">
        <div class="flex items-center gap-1.5 flex-wrap">${shiftsHtml}</div>
      </td>
      <td class="py-3 px-4 text-right space-x-1">
        <button onclick="editEmployee(${e.id})" class="p-1.5 text-slate-500 hover:text-slate-800 rounded bg-slate-100" title="Ver Perfil y Editar">
          <i class="fa-solid fa-pen-to-square"></i>
        </button>
        ${e.is_active ? `
          <button onclick="deactivateEmployee(${e.id})" class="p-1.5 text-rose-500 hover:text-rose-700 rounded bg-rose-50 transition cursor-pointer" title="Desactivar Empleado">
            <i class="fa-solid fa-user-xmark"></i>
          </button>
        ` : `
          <button onclick="activateEmployee(${e.id})" class="p-1.5 text-emerald-600 hover:text-emerald-800 rounded bg-emerald-50 transition cursor-pointer" title="Activar Empleado">
            <i class="fa-solid fa-user-check"></i>
          </button>
        `}
      </td>
    </tr>
  `;
  }).join("");

  renderPaginationControls({
    controlsId: "employees-pagination-controls",
    infoId: "employees-pagination-info",
    currentPage: currentEmployeePage,
    totalItems: totalEmployees,
    itemsPerPage: EMPLOYEES_PER_PAGE,
    onPageChangeName: "changeEmployeePage",
    itemName: "empleados"
  });
}

function changeEmployeePage(page) {
  currentEmployeePage = page;
  renderEmployeesTable();
}

function filterEmployeesTable(targetPage = 1) {
  const searchInput = document.getElementById("employee-search-input");
  const q = searchInput ? searchInput.value.toLowerCase().trim() : "";
  const shiftSelect = document.getElementById("employee-shift-filter");
  const shiftVal = shiftSelect ? shiftSelect.value : "";
  const holidayOtSelect = document.getElementById("employee-holiday-ot-filter");
  const holidayOtVal = holidayOtSelect ? holidayOtSelect.value : "";
  const statusSelect = document.getElementById("employee-status-filter");
  const statusVal = statusSelect ? statusSelect.value : "";

  filteredEmployeesList = currentEmployees.filter(e => {
    // Filtro por texto (nombre, código o PIN)
    if (q) {
      const match = (e.first_name && e.first_name.toLowerCase().includes(q)) ||
                    (e.last_name && e.last_name.toLowerCase().includes(q)) ||
                    (e.employee_code && e.employee_code.toLowerCase().includes(q)) ||
                    (e.biometric_pin && e.biometric_pin.toLowerCase().includes(q));
      if (!match) return false;
    }

    // Filtro por Estado (Activo / Inactivo)
    if (statusVal) {
      if (statusVal === "active" && !e.is_active) return false;
      if (statusVal === "inactive" && e.is_active) return false;
    }

    // Filtro por regla de horas extras en feriado/FDS
    if (holidayOtVal) {
      if (holidayOtVal === "100" && !e.generates_holiday_overtime) return false;
      if (holidayOtVal === "normal" && e.generates_holiday_overtime) return false;
    }

    // Filtro por Turno / Jornada
    if (shiftVal) {
      if (shiftVal === "default_only") {
        return !e.assigned_shifts || e.assigned_shifts.length === 0;
      }
      const sId = Number(shiftVal);
      const hasShift = e.assigned_shifts && e.assigned_shifts.some(s => Number(s.id) === sId);
      if (hasShift) return true;

      // Si seleccionaron la jornada predeterminada de oficina (código OFICINA_REGULAR o ID 1)
      const isDefShift = (sId === 1) || (currentShifts && currentShifts.some(s => Number(s.id) === sId && (s.code === "OFICINA_REGULAR" || (s.name && s.name.includes("Jornada Diurna Oficina")))));
      if (isDefShift && (!e.assigned_shifts || e.assigned_shifts.length === 0)) {
        return true;
      }

      return false;
    }

    return true;
  });

  updateEmployeesFilterCount();
  currentEmployeePage = (typeof targetPage === "number" && targetPage >= 1) ? targetPage : 1;
  renderEmployeesTable();
}

function updateEmployeesFilterCount() {
  const countBadge = document.getElementById("employees-filter-count");
  if (!countBadge) return;
  const searchInput = document.getElementById("employee-search-input");
  const shiftSelect = document.getElementById("employee-shift-filter");
  const holidayOtSelect = document.getElementById("employee-holiday-ot-filter");
  const statusSelect = document.getElementById("employee-status-filter");
  const isFiltered = (searchInput && searchInput.value.trim()) || (shiftSelect && shiftSelect.value) || (holidayOtSelect && holidayOtSelect.value) || (statusSelect && statusSelect.value);

  if (isFiltered) {
    countBadge.textContent = `${filteredEmployeesList.length} de ${currentEmployees.length} empleados`;
    countBadge.className = "text-xs font-semibold text-zkblue-700 bg-zkblue-50 px-2.5 py-1 rounded-md border border-zkblue-200";
  } else {
    countBadge.textContent = `${currentEmployees.length} empleados en total`;
    countBadge.className = "text-xs font-semibold text-slate-600 bg-slate-50 px-2.5 py-1 rounded-md border border-slate-200";
  }
}

function clearEmployeeFilters() {
  const searchInput = document.getElementById("employee-search-input");
  if (searchInput) searchInput.value = "";
  const shiftSelect = document.getElementById("employee-shift-filter");
  if (shiftSelect) shiftSelect.value = "";
  const holidayOtSelect = document.getElementById("employee-holiday-ot-filter");
  if (holidayOtSelect) holidayOtSelect.value = "";
  const statusSelect = document.getElementById("employee-status-filter");
  if (statusSelect) statusSelect.value = "";
  filterEmployeesTable();
}

function populateEmployeeShiftFilter() {
  const sel = document.getElementById("employee-shift-filter");
  if (!sel) return;
  const prev = sel.value;
  const activeShifts = (currentShifts || []).filter(s => s.is_active);
  let html = `<option value="">Todos los Turnos / Jornadas</option>`;
  html += activeShifts.map(s => `<option value="${s.id}">${escapeHtml(s.name)}</option>`).join("");
  html += `<option value="default_only">Solo Horario Predeterminado (Por Defecto)</option>`;
  sel.innerHTML = html;
  if (prev) sel.value = prev;
}

async function openEmployeeModal(editId = null) {
  document.getElementById("employee-form").reset();
  document.getElementById("emp-form-id").value = editId || "";
  
  const titleEl = document.getElementById("employee-modal-title");
  const subtitleEl = document.getElementById("employee-modal-subtitle");
  const codeInput = document.getElementById("emp-form-code");
  const pinInput = document.getElementById("emp-form-pin");
  
  const bioSection = document.getElementById("emp-bio-section");
  const faceCard = document.getElementById("emp-bio-face-card");
  const faceIcon = document.getElementById("emp-bio-face-icon");
  const faceText = document.getElementById("emp-bio-face-text");
  const fingerCard = document.getElementById("emp-bio-finger-card");
  const fingerIcon = document.getElementById("emp-bio-finger-icon");
  const fingerText = document.getElementById("emp-bio-finger-text");
  const summaryBadge = document.getElementById("emp-bio-summary-badge");

  const shiftsSection = document.getElementById("emp-shifts-section");
  const shiftsList = document.getElementById("emp-shifts-list");
  const shiftsBadge = document.getElementById("emp-shifts-count-badge");
  const addShiftBox = document.getElementById("emp-add-shift-box");
  const addShiftSelect = document.getElementById("emp-add-shift-select");
  const addShiftFrom = document.getElementById("emp-add-shift-from");

  // Requisitos 1 y 2: Código Empleado y PIN siempre de solo lectura / bloqueados
  if (codeInput) codeInput.readOnly = true;
  if (pinInput) pinInput.readOnly = true;

  // Llenar selector de turnos disponibles en el modal
  if (addShiftSelect) {
    const activeShifts = currentShifts.filter(s => s.is_active);
    addShiftSelect.innerHTML = activeShifts.map(s => 
      `<option value="${s.id}">${escapeHtml(s.name)} (${(s.entry_time || '').slice(0, 5)} - ${(s.exit_time || '').slice(0, 5)})${s.is_overnight ? ' [Nocturno]' : ''}</option>`
    ).join("");
  }
  if (addShiftFrom) {
    addShiftFrom.value = new Date().toISOString().split('T')[0];
  }

  if (editId) {
    // Modo Edición / Perfil de Empleado
    const e = currentEmployees.find(x => x.id === editId);
    if (e) {
      if (titleEl) titleEl.textContent = `Perfil y Edición: ${e.last_name}, ${e.first_name}`;
      if (subtitleEl) subtitleEl.textContent = `Código: ${e.employee_code} | PIN: ${e.biometric_pin} (Credenciales bloqueadas)`;
      
      codeInput.value = e.employee_code;
      pinInput.value = e.biometric_pin;
      document.getElementById("emp-form-firstname").value = e.first_name;
      document.getElementById("emp-form-lastname").value = e.last_name;
      document.getElementById("emp-form-doc").value = e.document_id || "";
      document.getElementById("emp-form-dept").value = e.department_id || "";
      document.getElementById("emp-form-position").value = e.position || "";
      document.getElementById("emp-form-email").value = e.email || "";

      const holidayOtCheckbox = document.getElementById("emp-form-generates-holiday-ot");
      if (holidayOtCheckbox) {
        holidayOtCheckbox.checked = Boolean(e.generates_holiday_overtime);
      }

      const isActiveCheckbox = document.getElementById("emp-form-is-active");
      if (isActiveCheckbox) {
        isActiveCheckbox.checked = (e.is_active !== false);
      }

      // Mostrar estado biométrico en perfil
      if (bioSection) {
        bioSection.classList.remove("hidden");

        // Rostro (SenseFace 2A)
        if (e.has_face) {
          faceCard.className = "flex items-center gap-2.5 p-2.5 rounded-lg border bg-blue-50/70 border-blue-200";
          faceIcon.className = "w-8 h-8 rounded-full flex items-center justify-center bg-blue-600 text-white shadow-sm";
          faceIcon.innerHTML = '<i class="fa-solid fa-user-check text-sm"></i>';
          faceText.className = "text-[11px] text-blue-700 font-semibold";
          faceText.textContent = "Registrado (SenseFace 2A)";
        } else {
          faceCard.className = "flex items-center gap-2.5 p-2.5 rounded-lg border bg-slate-50 border-slate-200 opacity-60";
          faceIcon.className = "w-8 h-8 rounded-full flex items-center justify-center bg-slate-200 text-slate-500";
          faceIcon.innerHTML = '<i class="fa-solid fa-user text-sm"></i>';
          faceText.className = "text-[11px] text-slate-400 font-medium";
          faceText.textContent = "No registrado";
        }

        // Huella Dactilar (SenseFace 2A)
        if (e.has_fingerprint) {
          fingerCard.className = "flex items-center gap-2.5 p-2.5 rounded-lg border bg-emerald-50/70 border-emerald-200";
          fingerIcon.className = "w-8 h-8 rounded-full flex items-center justify-center bg-emerald-600 text-white shadow-sm";
          fingerIcon.innerHTML = '<i class="fa-solid fa-fingerprint text-sm"></i>';
          fingerText.className = "text-[11px] text-emerald-700 font-semibold";
          fingerText.textContent = "Registrada (SenseFace 2A)";
        } else {
          fingerCard.className = "flex items-center gap-2.5 p-2.5 rounded-lg border bg-slate-50 border-slate-200 opacity-60";
          fingerIcon.className = "w-8 h-8 rounded-full flex items-center justify-center bg-slate-200 text-slate-500";
          fingerIcon.innerHTML = '<i class="fa-solid fa-fingerprint text-sm"></i>';
          fingerText.className = "text-[11px] text-slate-400 font-medium";
          fingerText.textContent = "No registrada";
        }

        // Resumen
        if (summaryBadge) {
          if (e.has_face && e.has_fingerprint) {
            summaryBadge.className = "text-[11px] font-mono font-semibold px-2 py-0.5 rounded bg-emerald-100 text-emerald-800";
            summaryBadge.textContent = "Rostro + Huella";
          } else if (e.has_face) {
            summaryBadge.className = "text-[11px] font-mono font-semibold px-2 py-0.5 rounded bg-blue-100 text-blue-800";
            summaryBadge.textContent = "Solo Rostro";
          } else if (e.has_fingerprint) {
            summaryBadge.className = "text-[11px] font-mono font-semibold px-2 py-0.5 rounded bg-emerald-100 text-emerald-800";
            summaryBadge.textContent = "Solo Huella";
          } else {
            summaryBadge.className = "text-[11px] font-mono font-semibold px-2 py-0.5 rounded bg-amber-100 text-amber-800";
            summaryBadge.textContent = "Sin Biometría";
          }
        }
      }

      // Requisito 3: Mostrar turnos asignados del colaborador
      if (shiftsSection) shiftsSection.classList.remove("hidden");
      if (addShiftBox) addShiftBox.classList.remove("hidden");
      loadEmployeeShiftsInModal(editId);
    }
  } else {
    // Modo Registro de Nuevo Empleado
    if (titleEl) titleEl.textContent = "Registrar Nuevo Empleado";
    if (subtitleEl) subtitleEl.textContent = "El código y PIN se generan de forma automática y segura";
    if (bioSection) bioSection.classList.add("hidden");

    // Asignación de Código y PIN libres por autogeneración (Requisitos 1 y 2)
    codeInput.value = "Calculando...";
    pinInput.value = "Calculando...";

    try {
      const credRes = await fetchWithAuth("/api/employees/next-available-credentials");
      if (credRes.ok) {
        const creds = await credRes.json();
        codeInput.value = creds.next_code || "";
        pinInput.value = creds.next_pin || "";
      } else {
        codeInput.value = "";
        pinInput.value = "";
      }
    } catch (err) {
      console.warn("No se pudieron pre-calcular credenciales:", err);
    }

    // Mensaje en sección de turnos para nuevo empleado
    const holidayOtCheckboxNew = document.getElementById("emp-form-generates-holiday-ot");
    if (holidayOtCheckboxNew) {
      holidayOtCheckboxNew.checked = false;
    }
    const isActiveCheckboxNew = document.getElementById("emp-form-is-active");
    if (isActiveCheckboxNew) {
      isActiveCheckboxNew.checked = true;
    }
    if (shiftsSection) shiftsSection.classList.remove("hidden");
    if (shiftsBadge) shiftsBadge.textContent = "Por Defecto";
    if (shiftsList) {
      shiftsList.innerHTML = `
        <div class="p-3 bg-white border border-dashed border-slate-300 rounded-lg text-slate-500 text-xs">
          <i class="fa-solid fa-circle-info text-sky-600 mr-1.5"></i>
          Al guardar este nuevo colaborador, se le asignará la <b>Jornada Diurna Oficina</b> por defecto. Luego podrás abrir su perfil para asignarle turnos rotativos adicionales si lo requieres.
        </div>
      `;
    }
    if (addShiftBox) addShiftBox.classList.add("hidden");
  }

  openModal("employee-modal");
}

async function loadEmployeeShiftsInModal(employeeId) {
  const listEl = document.getElementById("emp-shifts-list");
  const badgeEl = document.getElementById("emp-shifts-count-badge");
  if (!listEl) return;

  listEl.innerHTML = `<p class="text-slate-400 text-[11px] italic py-1"><i class="fa-solid fa-spinner fa-spin"></i> Cargando turnos asignados...</p>`;

  try {
    const res = await fetchWithAuth(`/api/employees/${employeeId}/shifts`);
    if (!res.ok) {
      listEl.innerHTML = `<p class="text-rose-500 text-[11px]">Error al consultar turnos del colaborador.</p>`;
      return;
    }
    const data = await res.json();
    const shifts = data.shifts || [];
    if (badgeEl) {
      badgeEl.textContent = `${shifts.length} ${shifts.length === 1 ? 'turno activo' : 'turnos activos'}`;
    }

    if (!shifts.length) {
      const def = data.default_shift;
      listEl.innerHTML = `
        <div class="p-2.5 rounded-lg border border-dashed border-slate-300 bg-white flex items-center justify-between text-xs">
          <div>
            <span class="font-bold text-slate-700">${escapeHtml(def ? def.name : 'Jornada Diurna Oficina')}</span>
            <span class="text-[10px] text-slate-400 block font-mono">Horario Predeterminado (${def ? def.entry_time : '08:00'} - ${def ? def.exit_time : '17:00'})</span>
          </div>
          <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-slate-100 text-slate-600 border border-slate-200">Por Defecto</span>
        </div>
      `;
      return;
    }

    listEl.innerHTML = shifts.map(s => `
      <div class="p-2.5 rounded-lg border border-slate-200 bg-white hover:border-sky-300 transition flex items-center justify-between text-xs shadow-2xs">
        <div class="flex items-center gap-2.5">
          <span class="w-2.5 h-2.5 rounded-full ${s.is_overnight ? 'bg-indigo-500' : 'bg-emerald-500'} shrink-0"></span>
          <div>
            <div class="flex items-center gap-1.5">
              <span class="font-bold text-slate-800 text-xs">${escapeHtml(s.shift_name)}</span>
              ${s.is_overnight ? '<span class="text-[9px] font-bold px-1.5 py-0.2 rounded bg-indigo-50 text-indigo-700 border border-indigo-200">Nocturno</span>' : ''}
            </div>
            <div class="text-[10px] text-slate-500 font-mono mt-0.5">
              Entrada: <b>${s.entry_time}</b> | Salida: <b>${s.exit_time}</b>
              ${s.effective_from ? ` &bull; Desde: <b>${s.effective_from}</b>` : ''}
            </div>
          </div>
        </div>
        <button type="button" onclick="removeShiftFromCurrentEmployee(${s.assignment_id}, ${jsArg(s.shift_name)})" class="px-2.5 py-1 rounded-md text-[11px] font-semibold text-rose-600 hover:text-rose-700 bg-rose-50 hover:bg-rose-100 border border-rose-200 transition flex items-center gap-1" title="Quitar este turno del empleado">
          <i class="fa-solid fa-trash-can text-[10px]"></i> Quitar
        </button>
      </div>
    `).join("");
  } catch (err) {
    console.error("loadEmployeeShiftsInModal error:", err);
    listEl.innerHTML = `<p class="text-rose-500 text-[11px]">Error de red al cargar turnos.</p>`;
  }
}

async function addShiftToCurrentEmployee() {
  const empId = document.getElementById("emp-form-id").value;
  if (!empId) {
    showToast("Primero guarda el empleado para poder asignarle turnos.", "warning");
    return;
  }

  const shiftId = document.getElementById("emp-add-shift-select")?.value;
  const effFrom = document.getElementById("emp-add-shift-from")?.value || new Date().toISOString().split('T')[0];

  if (!shiftId) {
    showToast("Selecciona un turno para asignar", "error");
    return;
  }

  try {
    const res = await fetchWithAuth(`/api/employees/${empId}/shifts`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        shift_id: parseInt(shiftId),
        effective_from: effFrom,
        days_of_week: "1,2,3,4,5,6,7",
        replace_previous: false
      })
    });

    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Error al asignar turno", "error");
      return;
    }

    showToast(data.message || "Turno asignado exitosamente al colaborador", "success");
    loadEmployeeShiftsInModal(empId);
    loadShifts();
  } catch (err) {
    console.error("addShiftToCurrentEmployee error:", err);
    showToast("Error de conexión al asignar turno", "error");
  }
}

async function removeShiftFromCurrentEmployee(assignmentId, shiftName) {
  const empId = document.getElementById("emp-form-id").value;
  if (!empId) return;

  if (!confirm(`¿Estás seguro de quitar el turno "${shiftName}" de este colaborador?`)) {
    return;
  }

  try {
    const res = await fetchWithAuth(`/api/employees/${empId}/shifts/${assignmentId}`, {
      method: "DELETE"
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Error al quitar turno", "error");
      return;
    }

    showToast(data.message || "Turno quitado exitosamente", "info");
    loadEmployeeShiftsInModal(empId);
    loadShifts();
  } catch (err) {
    console.error("removeShiftFromCurrentEmployee error:", err);
    showToast("Error de conexión al quitar turno", "error");
  }
}

function editEmployee(id) { openEmployeeModal(id); }

async function saveEmployee(e) {
  e.preventDefault();
  const id = document.getElementById("emp-form-id").value;
  const deptVal = document.getElementById("emp-form-dept").value;
  const holidayOtEl = document.getElementById("emp-form-generates-holiday-ot");
  const isActiveEl = document.getElementById("emp-form-is-active");
  const payload = {
    employee_code: document.getElementById("emp-form-code").value,
    biometric_pin: document.getElementById("emp-form-pin").value,
    first_name: document.getElementById("emp-form-firstname").value,
    last_name: document.getElementById("emp-form-lastname").value,
    document_id: document.getElementById("emp-form-doc").value || null,
    department_id: deptVal ? parseInt(deptVal) : null,
    position: document.getElementById("emp-form-position").value || null,
    email: document.getElementById("emp-form-email").value || null,
    generates_holiday_overtime: holidayOtEl ? holidayOtEl.checked : false,
    is_active: isActiveEl ? isActiveEl.checked : true
  };

  try {
    const url = id ? `/api/employees/${id}` : "/api/employees";
    const method = id ? "PUT" : "POST";
    const res = await fetchWithAuth(url, {
      method: method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if (!res.ok) {
      const err = await res.json();
      showToast(err.detail || "Error al guardar empleado", "error");
      return;
    }
    showToast(id ? "Perfil de empleado actualizado exitosamente" : "Empleado registrado exitosamente", "success");
    closeModal("employee-modal");
    await loadEmployees(Boolean(id));
    loadDashboardStats();
  } catch (err) {
    showToast("Error al conectar con el servidor", "error");
  }
}

async function toggleEmployeeHolidayOt(id, enable) {
  try {
    const emp = currentEmployees.find(x => x.id === id);
    const empName = emp ? `${emp.last_name}, ${emp.first_name}` : `Empleado #${id}`;
    const res = await fetchWithAuth(`/api/employees/${id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ generates_holiday_overtime: enable })
    });
    if (!res.ok) {
      const err = await res.json();
      showToast(err.detail || "Error al actualizar configuración de horas extras", "error");
      return;
    }
    const updated = await res.json();
    if (emp) {
      emp.generates_holiday_overtime = updated.generates_holiday_overtime;
    }
    showToast(`${empName}: ${enable ? 'Activado 100% en Feriados y FDS' : 'Cambiado a Normal (8h Base)'}`, "success");
    filterEmployeesTable();
  } catch (err) {
    console.error("toggleEmployeeHolidayOt error:", err);
    showToast("Error de conexión al actualizar empleado", "error");
  }
}

async function activateEmployee(id) {
  const emp = currentEmployees.find(x => x.id === id);
  const empName = emp ? `${emp.last_name}, ${emp.first_name}` : `Empleado #${id}`;
  if (!confirm(`¿Deseas activar nuevamente al empleado ${empName}?\n\nSe le devolverán al biométrico las huellas y el rostro guardados al darlo de baja.`)) return;
  try {
    const res = await fetchWithAuth(`/api/employees/${id}/activate`, { method: "POST" });
    if (res.ok) {
      showToast(`Empleado ${empName} activado exitosamente`, "success");
      await loadEmployees();
      loadDashboardStats();
    } else {
      const err = await res.json();
      showToast(err.detail || "Error al activar empleado", "error");
    }
  } catch (err) {
    showToast("Error de conexión al activar empleado", "error");
  }
}

async function deactivateEmployee(id) {
  const emp = currentEmployees.find(x => x.id === id);
  const empName = emp ? `${emp.last_name}, ${emp.first_name}` : `Empleado #${id}`;
  if (!confirm(`¿Deseas dar de baja a ${empName}?\n\nSe quedará en el biométrico con su mismo PIN (como "BAJA - ..."), pero se le borrarán huellas, rostro, tarjeta y clave para que no pueda marcar. Así el equipo no le da ese PIN a otra persona.`)) return;
  try {
    const res = await fetchWithAuth(`/api/employees/${id}`, { method: "DELETE" });
    if (res.ok) {
      showToast(`Empleado ${empName} desactivado`, "info");
      await loadEmployees();
      loadDashboardStats();
    } else {
      const err = await res.json();
      showToast(err.detail || "Error al desactivar empleado", "error");
    }
  } catch (err) {
    showToast("Error al desactivar", "error");
  }
}

function openImportEmployeesModal() { openModal("import-emp-modal"); }

async function uploadEmployeesFile(e) {
  e.preventDefault();
  const input = document.getElementById("emp-file-input");
  if (!input.files.length) return;

  const formData = new FormData();
  formData.append("file", input.files[0]);
  showToast("Importando planilla...", "info");

  try {
    const res = await fetchWithAuth("/api/employees/import", { method: "POST", body: formData });
    if (!res.ok) {
      showToast("Error al procesar archivo", "error");
      return;
    }
    const result = await res.json();
    showToast(`Importación completada: ${result.imported_count} nuevos, ${result.updated_count} actualizados.`, "success");
    closeModal("import-emp-modal");
    loadEmployees();
    loadDashboardStats();
  } catch (err) {
    showToast("Fallo en la importación", "error");
  }
}

// =========================================================================
// TURNOS Y HORARIOS
// =========================================================================
async function loadShifts() {
  try {
    const res = await fetchWithAuth("/api/shifts");
    if (!res.ok) return;
    currentShifts = await res.json();
    renderShiftsGrid();
    populateShiftDropdowns();
  } catch (err) {
    console.error(err);
  }
}

function formatTimeSafe(val, defaultTime = "08:00:00") {
  if (!val) return defaultTime;
  val = String(val).trim();
  const parts = val.split(":");
  const hh = (parts[0] || "00").padStart(2, "0");
  const mm = (parts[1] || "00").padStart(2, "0");
  const ss = (parts[2] || "00").padStart(2, "0");
  return `${hh}:${mm}:${ss}`;
}

function renderShiftsGrid() {
  const container = document.getElementById("shifts-grid");
  if (!container) return;
  if (!currentShifts.length) {
    container.innerHTML = `<div class="col-span-3 text-center py-8 text-slate-400 bg-white rounded-xl border">No hay turnos configurados.</div>`;
    return;
  }

  container.innerHTML = currentShifts.map(s => {
    const isDefaultShift = (s.code === "OFICINA_REGULAR" || (s.name || "").toLowerCase().includes("jornada diurna oficina"));
    const assigned = s.assigned_count || 0;
    const isAssigned = assigned > 0;
    return `
    <div id="shift-card-${s.id}" data-shift-id="${s.id}" class="bg-white rounded-xl p-5 shadow-sm border ${isDefaultShift ? 'border-sky-300 ring-1 ring-sky-200 shadow-sky-50' : 'border-slate-200'} hover:shadow-md transition flex flex-col justify-between ${!s.is_active ? 'opacity-80 bg-slate-50/50' : ''}">
      <div>
        <div class="flex justify-between items-start mb-2 gap-2">
          <div>
            <h4 class="font-bold text-slate-800 text-sm flex items-center gap-1.5 flex-wrap">
              ${escapeHtml(s.name)}
              ${isDefaultShift ? `<span class="px-2 py-0.5 rounded text-[10px] font-bold bg-sky-100 text-zkblue-800 border border-sky-300 flex items-center gap-1" title="Turno base predeterminado del sistema (aplica por defecto a empleados sin jornada asignada)"><i class="fa-solid fa-star text-[9px] text-amber-500"></i> Predeterminado</span>` : ''}
            </h4>
            <div class="flex items-center gap-2 mt-1">
              <span class="px-2 py-0.5 rounded text-[10px] font-mono font-bold bg-slate-100 text-slate-600">${escapeHtml(s.code)}</span>
              ${s.is_active 
                ? `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200 flex items-center gap-1"><i class="fa-solid fa-circle text-[6px]"></i> Activo</span>` 
                : `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-100 text-slate-500 border border-slate-200 flex items-center gap-1"><i class="fa-solid fa-circle text-[6px]"></i> Inactivo</span>`
              }
            </div>
          </div>
        </div>
        <div class="my-3 flex items-center justify-around bg-slate-50 p-3 rounded-lg border font-mono text-center">
          <div>
            <span class="text-[10px] text-slate-400 block uppercase">Entrada</span>
            <span class="text-sm font-bold text-emerald-600">${(s.entry_time || '').slice(0, 5)}</span>
          </div>
          <i class="fa-solid fa-arrow-right text-slate-300"></i>
          <div>
            <span class="text-[10px] text-slate-400 block uppercase">Salida</span>
            <span class="text-sm font-bold text-zkblue-600">${(s.exit_time || '').slice(0, 5)}</span>
          </div>
        </div>
        <div class="space-y-1 text-xs text-slate-500 mb-4">
          <div>&bull; Gracia atraso: <b>${s.grace_period_minutes} min</b></div>
          <div>&bull; Almuerzo oficial: <b>${s.break_duration_minutes} min</b></div>
          <div>&bull; Descanso si no marca: <b>${s.unmarked_break_penalty_minutes != null ? s.unmarked_break_penalty_minutes : 60} min</b></div>
          <div>&bull; Horas por jornada: <b>${((s.expected_work_minutes || 480) / 60.0).toFixed(1)} h (${s.expected_work_minutes || 480} min)</b></div>
          <div>&bull; ¿Genera horas extras?: <b>${s.generates_overtime !== false ? '<span class="text-emerald-600 font-semibold">Sí</span>' : '<span class="text-slate-500 font-semibold">No (Solo tiempo total)</span>'}</b></div>
          <div>&bull; Cruza medianoche: <b>${s.is_overnight ? 'Sí (Nocturno)' : 'No'}</b></div>
          <div class="flex items-center justify-between pt-1">
            <span>&bull; Empleados asignados:</span>
            ${isAssigned 
              ? `<button onclick="viewShiftEmployees(${s.id})" class="text-zkblue-600 hover:text-zkblue-800 font-bold hover:underline cursor-pointer inline-flex items-center gap-1 bg-sky-50 hover:bg-sky-100 px-2 py-0.5 rounded border border-sky-200 text-xs transition shadow-xs" title="Ver empleados asignados a este turno">
                   <i class="fa-solid fa-users text-[10px]"></i>
                   <span>${assigned} ${assigned === 1 ? 'empleado' : 'empleados'}</span>
                   <i class="fa-solid fa-arrow-up-right-from-square text-[9px] text-sky-500"></i>
                 </button>`
              : `<span class="text-slate-400 font-medium">${isDefaultShift ? 'Por defecto (restantes)' : '0 empleados'}</span>`
            }
          </div>
        </div>
      </div>
      <div class="pt-3 border-t border-slate-100 flex items-center justify-between gap-2 mt-auto">
        ${isDefaultShift 
          ? `<span class="text-xs font-semibold px-2.5 py-1.5 rounded-lg border bg-slate-50 text-slate-400 border-slate-200 cursor-not-allowed flex items-center gap-1.5" title="El turno predeterminado siempre permanece activo"><i class="fa-solid fa-lock text-[10px]"></i> Base Activo</span>`
          : `<button onclick="toggleShiftActive(${s.id}, ${!s.is_active})" class="text-xs font-semibold px-2.5 py-1.5 rounded-lg border transition flex items-center gap-1.5 ${s.is_active ? 'bg-amber-50 text-amber-700 border-amber-200 hover:bg-amber-100' : 'bg-emerald-50 text-emerald-700 border-emerald-200 hover:bg-emerald-100'}" title="${s.is_active ? 'Desactivar este turno' : 'Activar este turno'}">
              <i class="fa-solid ${s.is_active ? 'fa-pause' : 'fa-play'} text-[10px]"></i>
              ${s.is_active ? 'Desactivar' : 'Activar'}
            </button>`
        }
        <div class="flex items-center gap-1.5">
          <button onclick="openShiftModal(${s.id})" class="text-xs font-semibold px-2.5 py-1.5 rounded-lg bg-slate-50 text-slate-700 border border-slate-200 hover:bg-slate-100 transition flex items-center gap-1.5" title="Editar configuración del turno">
            <i class="fa-solid fa-pen-to-square text-[10px]"></i>
            Editar
          </button>
          ${isDefaultShift 
            ? `<button onclick="confirmDeleteShift(${s.id})" class="text-xs font-semibold px-2.5 py-1.5 rounded-lg bg-slate-100 text-slate-400 border border-slate-200 hover:bg-slate-200 transition flex items-center gap-1.5 cursor-not-allowed" title="Turno predeterminado del sistema (no eliminable)">
                <i class="fa-solid fa-shield-halved text-[10px] text-sky-600"></i>
                Eliminar
              </button>`
            : `<button onclick="confirmDeleteShift(${s.id})" class="text-xs font-semibold px-2.5 py-1.5 rounded-lg transition flex items-center gap-1.5 ${isAssigned ? 'bg-slate-100 text-slate-400 border border-slate-200 hover:bg-slate-200' : 'bg-rose-50 text-rose-700 border border-rose-200 hover:bg-rose-100'}" title="${isAssigned ? 'Turno asignado a empleados (bloqueado)' : 'Eliminar turno'}">
                <i class="fa-solid ${isAssigned ? 'fa-lock' : 'fa-trash-can'} text-[10px]"></i>
                Eliminar
              </button>`
          }
        </div>
      </div>
    </div>
  `}).join("");
}

function openShiftModal(editId = null) {
  const form = document.getElementById("shift-form");
  if (!form) return;
  form.reset();
  const idInput = document.getElementById("shift-form-id");
  const titleEl = document.getElementById("shift-modal-title");
  const submitBtn = document.getElementById("shift-form-submit-btn");

  if (editId !== null && editId !== undefined) {
    const shift = currentShifts.find(s => Number(s.id) === Number(editId));
    if (!shift) return;
    if (idInput) idInput.value = String(shift.id);
    if (titleEl) titleEl.textContent = `Editar Turno: ${shift.name}`;
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.innerHTML = '<i class="fa-solid fa-floppy-disk mr-1"></i> Guardar Cambios';
    }

    document.getElementById("shift-form-code").value = shift.code || "";
    document.getElementById("shift-form-name").value = shift.name || "";
    document.getElementById("shift-form-entry").value = (shift.entry_time || "08:00").slice(0, 5);
    document.getElementById("shift-form-exit").value = (shift.exit_time || "17:00").slice(0, 5);
    document.getElementById("shift-form-grace").value = shift.grace_period_minutes ?? 5;
    document.getElementById("shift-form-break").value = shift.break_duration_minutes ?? 30;
    const unmarkedEl = document.getElementById("shift-form-unmarked-break");
    if (unmarkedEl) unmarkedEl.value = shift.unmarked_break_penalty_minutes ?? 60;
    const expHoursEl = document.getElementById("shift-form-expected-hours") || document.getElementById("shift-form-expected-work");
    if (expHoursEl) {
      const mins = shift.expected_work_minutes ?? 480;
      const hrs = mins / 60.0;
      expHoursEl.value = Number.isInteger(hrs) ? hrs : parseFloat(hrs.toFixed(2));
    }
    const genOtEl = document.getElementById("shift-form-generates-overtime");
    if (genOtEl) genOtEl.value = (shift.generates_overtime === false) ? "false" : "true";
    document.getElementById("shift-form-overnight").checked = Boolean(shift.is_overnight);
  } else {
    if (idInput) idInput.value = "";
    if (titleEl) titleEl.textContent = "Configurar Nuevo Turno";
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.innerHTML = '<i class="fa-solid fa-plus mr-1"></i> Crear Turno';
    }
    document.getElementById("shift-form-code").value = "";
    document.getElementById("shift-form-name").value = "";
    document.getElementById("shift-form-entry").value = "08:00";
    document.getElementById("shift-form-exit").value = "17:00";
    document.getElementById("shift-form-grace").value = "5";
    document.getElementById("shift-form-break").value = "30";
    const unmarkedEl = document.getElementById("shift-form-unmarked-break");
    if (unmarkedEl) unmarkedEl.value = "30";
    const expHoursEl = document.getElementById("shift-form-expected-hours") || document.getElementById("shift-form-expected-work");
    if (expHoursEl) expHoursEl.value = "8";
    const genOtEl = document.getElementById("shift-form-generates-overtime");
    if (genOtEl) genOtEl.value = "true";
    document.getElementById("shift-form-overnight").checked = false;
  }
  openModal("shift-modal");
}

async function saveShift(e) {
  e.preventDefault();
  const idInput = document.getElementById("shift-form-id");
  const shiftId = idInput ? idInput.value.trim() : "";
  const isEditing = Boolean(shiftId);

  const codeVal = document.getElementById("shift-form-code").value.trim();
  const nameVal = document.getElementById("shift-form-name").value.trim();
  const entryVal = formatTimeSafe(document.getElementById("shift-form-entry").value, "08:00:00");
  const exitVal = formatTimeSafe(document.getElementById("shift-form-exit").value, "17:00:00");
  const graceVal = parseInt(document.getElementById("shift-form-grace").value) || 0;
  const breakVal = parseInt(document.getElementById("shift-form-break").value) || 0;
  const unmarkedVal = parseInt(document.getElementById("shift-form-unmarked-break")?.value) ?? breakVal;
  const hoursInput = parseFloat(document.getElementById("shift-form-expected-hours")?.value || document.getElementById("shift-form-expected-work")?.value);
  const expectedWorkVal = !isNaN(hoursInput) && hoursInput > 0 ? Math.round(hoursInput * 60) : 480;
  const generatesOvertimeVal = document.getElementById("shift-form-generates-overtime")?.value !== "false";
  const overnightVal = document.getElementById("shift-form-overnight").checked;

  if (!codeVal) {
    showToast("El código del turno es obligatorio", "error");
    return;
  }
  if (!nameVal) {
    showToast("El nombre del turno es obligatorio", "error");
    return;
  }

  // Confirmación explícita solicitada por el usuario antes de proceder
  const confirmMsg = isEditing
    ? `¿Está seguro de guardar los cambios en la jornada "${nameVal}"?\n\n` +
      `• Horario: ${entryVal.slice(0, 5)} a ${exitVal.slice(0, 5)}\n` +
      `• Tolerancia de atraso: ${graceVal} min\n` +
      `• Almuerzo reglamentario: ${breakVal} min\n` +
      `• Descanso si no marca almuerzo: ${unmarkedVal} min\n` +
      `• Horas por jornada: ${(expectedWorkVal / 60).toFixed(1)}h\n\n` +
      `Al confirmar, la ventana se cerrará y la información se actualizará de inmediato.`
    : `¿Está seguro de crear el nuevo turno "${nameVal}"?`;

  const confirmed = confirm(confirmMsg);
  if (!confirmed) return;

  const submitBtn = document.getElementById("shift-form-submit-btn");
  const prevBtnHtml = submitBtn ? submitBtn.innerHTML : "";
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.innerHTML = `<i class="fa-solid fa-circle-notch fa-spin mr-1.5"></i> <span>Guardando...</span>`;
  }

  const payload = {
    code: codeVal,
    name: nameVal,
    entry_time: entryVal,
    exit_time: exitVal,
    grace_period_minutes: graceVal,
    break_duration_minutes: breakVal,
    unmarked_break_penalty_minutes: isNaN(unmarkedVal) ? breakVal : unmarkedVal,
    expected_work_minutes: expectedWorkVal,
    generates_overtime: generatesOvertimeVal,
    is_overnight: overnightVal
  };

  try {
    const url = isEditing ? `/api/shifts/${shiftId}` : "/api/shifts";
    const method = isEditing ? "PUT" : "POST";

    const res = await fetchWithAuth(url, {
      method: method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const data = await res.json();
    if (!res.ok) {
      let errMsg = "Error al guardar turno";
      if (typeof data.detail === "string") errMsg = data.detail;
      else if (Array.isArray(data.detail)) errMsg = data.detail.map(d => d.msg || JSON.stringify(d)).join(", ");
      showToast(errMsg, "error");
      return;
    }

    // 1. Cerrar inmediatamente la ventana auxiliar (modal)
    closeModal("shift-modal");

    // 2. Notificación clara de éxito
    showToast(isEditing ? `¡Éxito! Cambios en la jornada "${nameVal}" guardados correctamente.` : `Jornada "${nameVal}" configurada exitosamente.`, "success");

    // 3. Recargar inmediatamente los datos actualizados sin necesidad de F5
    await loadShifts();

    // 4. Efecto visual de confirmación sobre la tarjeta del turno actualizado
    if (isEditing && shiftId) {
      setTimeout(() => {
        const card = document.getElementById(`shift-card-${shiftId}`);
        if (card) {
          card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
          card.classList.add("ring-2", "ring-[#EE7623]", "shadow-lg");
          setTimeout(() => {
            card.classList.remove("ring-2", "ring-[#EE7623]", "shadow-lg");
          }, 3000);
        }
      }, 100);
    }
  } catch (err) {
    console.error("saveShift error:", err);
    showToast("Error de conexión al guardar el turno", "error");
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      if (prevBtnHtml) submitBtn.innerHTML = prevBtnHtml;
    }
  }
}

async function toggleShiftActive(shiftId, newState) {
  const shift = currentShifts.find(s => Number(s.id) === Number(shiftId));
  const shiftName = shift ? shift.name : `Turno #${shiftId}`;
  const isDefaultShift = shift && (shift.code === "OFICINA_REGULAR" || (shift.name || "").toLowerCase().includes("jornada diurna oficina"));

  if (!newState && isDefaultShift) {
    showToast(`No se puede desactivar el turno "${shiftName}". Es el horario predeterminado del sistema.`, "error");
    return;
  }

  const actionText = newState ? "activado" : "desactivado";
  try {
    const res = await fetchWithAuth(`/api/shifts/${shiftId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ is_active: newState })
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Error al cambiar estado del turno", "error");
      return;
    }
    showToast(`Turno "${shiftName}" ${actionText} exitosamente`, "success");
    loadShifts();
  } catch (err) {
    console.error(err);
    showToast("Error de conexión al actualizar estado del turno", "error");
  }
}

async function confirmDeleteShift(shiftId) {
  const shift = currentShifts.find(s => Number(s.id) === Number(shiftId));
  const name = shift ? shift.name : `Turno #${shiftId}`;
  const isDefaultShift = shift && (shift.code === "OFICINA_REGULAR" || (shift.name || "").toLowerCase().includes("jornada diurna oficina"));

  if (isDefaultShift) {
    showToast(`No se puede eliminar el turno "${name}". Es el horario predeterminado del sistema.`, "error");
    return;
  }

  const assigned = shift ? (shift.assigned_count || 0) : 0;

  // Si tiene empleados asignados, bloquear inmediatamente y mostrar alerta
  if (assigned > 0) {
    showToast(`No se puede eliminar "${name}". Tiene ${assigned} empleado(s) asignado(s). Primero desasigne los empleados o use "Desactivar".`, "error");
    return;
  }

  const confirmed = confirm(`¿Está seguro de que desea eliminar el turno "${name}"?\n\nEsta acción no se puede deshacer.`);
  if (!confirmed) return;
  
  try {
    const res = await fetchWithAuth(`/api/shifts/${shiftId}`, {
      method: "DELETE"
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "No se pudo eliminar el turno", "error");
      return;
    }
    showToast(`Turno "${name}" eliminado exitosamente`, "info");
    loadShifts();
  } catch (err) {
    console.error(err);
    showToast("Error de conexión al eliminar el turno", "error");
  }
}

let currentShiftModalEmployees = [];
let currentShiftModalShiftId = null;

async function viewShiftEmployees(shiftId) {
  currentShiftModalShiftId = Number(shiftId);
  const shift = currentShifts.find(s => Number(s.id) === currentShiftModalShiftId);
  const shiftName = shift ? shift.name : `Turno #${shiftId}`;
  const shiftCode = shift ? shift.code : "";

  const titleEl = document.getElementById("shift-employees-modal-title");
  const subEl = document.getElementById("shift-employees-modal-subtitle");
  const countEl = document.getElementById("shift-employees-modal-count");
  const tbody = document.getElementById("shift-employees-modal-tbody");
  const searchInput = document.getElementById("shift-employees-search-input");
  const filteredCountEl = document.getElementById("shift-employees-filtered-count");

  if (titleEl) titleEl.textContent = `Empleados Asignados — ${shiftName}`;
  if (subEl) subEl.textContent = `Código: ${shiftCode} • Horario: ${(shift?.entry_time || '').slice(0, 5)} a ${(shift?.exit_time || '').slice(0, 5)}`;
  if (countEl) countEl.textContent = "Consultando base de datos...";
  if (filteredCountEl) filteredCountEl.textContent = "";
  if (searchInput) searchInput.value = "";
  if (tbody) tbody.innerHTML = `<tr><td colspan="6" class="p-8 text-center text-slate-400 font-sans"><i class="fa-solid fa-circle-notch fa-spin mr-2 text-zkblue-600"></i>Cargando lista de empleados...</td></tr>`;

  openModal("shift-employees-modal");

  try {
    const res = await fetchWithAuth(`/api/shifts/${shiftId}/employees`);
    if (!res.ok) {
      if (tbody) tbody.innerHTML = `<tr><td colspan="6" class="p-8 text-center text-rose-500 font-sans">Error al consultar los empleados asignados.</td></tr>`;
      return;
    }
    const data = await res.json();
    const employees = data.employees || [];
    currentShiftModalEmployees = employees;

    if (countEl) countEl.textContent = `Total: ${employees.length} ${employees.length === 1 ? 'empleado asignado' : 'empleados asignados'}`;

    filterShiftEmployeesTable("");
  } catch (err) {
    console.error("viewShiftEmployees error:", err);
    if (tbody) tbody.innerHTML = `<tr><td colspan="6" class="p-8 text-center text-rose-500 font-sans">Error de conexión al obtener empleados</td></tr>`;
  }
}

function filterShiftEmployeesTable(query = "") {
  const tbody = document.getElementById("shift-employees-modal-tbody");
  const filteredCountEl = document.getElementById("shift-employees-filtered-count");
  if (!tbody) return;

  const q = (query || "").trim().toLowerCase();
  const list = currentShiftModalEmployees || [];

  if (!list.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="p-8 text-center text-slate-400 font-sans">No hay empleados asignados a este turno actualmente.</td></tr>`;
    if (filteredCountEl) filteredCountEl.textContent = "";
    return;
  }

  const matches = q ? list.filter(e => {
    const name = (e.full_name || "").toLowerCase();
    const code = (e.employee_code || "").toLowerCase();
    const pin = (e.biometric_pin || "").toLowerCase();
    const dept = (e.department || "").toLowerCase();
    return name.includes(q) || code.includes(q) || pin.includes(q) || dept.includes(q);
  }) : list;

  if (filteredCountEl) {
    filteredCountEl.textContent = q ? `Mostrando ${matches.length} de ${list.length}` : `Total: ${list.length}`;
  }

  if (!matches.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="p-8 text-center text-slate-400 font-sans">No se encontraron empleados que coincidan con "${query}".</td></tr>`;
    return;
  }

  tbody.innerHTML = matches.map(e => `
    <tr class="hover:bg-slate-50 transition items-center">
      <td class="p-3 font-mono font-bold text-slate-700">${escapeHtml(e.employee_code || e.biometric_pin)}</td>
      <td class="p-3 font-sans font-semibold text-slate-900">${escapeHtml(e.full_name)}</td>
      <td class="p-3 font-sans text-slate-600">${e.department || 'Sin departamento'}</td>
      <td class="p-3 text-center text-slate-500 font-mono">${e.effective_from || '-'}</td>
      <td class="p-3 text-center">
        ${e.is_active 
          ? `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">Activo</span>`
          : `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-100 text-slate-500 border border-slate-200">Inactivo</span>`
        }
      </td>
      <td class="p-3 text-right">
        <div class="inline-flex items-center gap-1.5 justify-end">
          <button onclick="openChangeShiftModal(${e.employee_id})" class="px-2.5 py-1 rounded-lg bg-sky-50 text-sky-700 hover:bg-sky-100 border border-sky-200 text-xs font-sans font-semibold transition flex items-center gap-1" title="Cambiar a otra jornada">
            <i class="fa-solid fa-right-left text-[10px]"></i> Cambiar
          </button>
          <button onclick="unassignEmployeeFromShift(${e.id})" class="px-2.5 py-1 rounded-lg bg-rose-50 text-rose-700 hover:bg-rose-100 border border-rose-200 text-xs font-sans font-semibold transition flex items-center gap-1" title="Quitar de esta jornada">
            <i class="fa-solid fa-user-minus text-[10px]"></i> Quitar
          </button>
        </div>
      </td>
    </tr>
  `).join("");
}

async function unassignEmployeeFromShift(assignmentId) {
  const emp = currentShiftModalEmployees.find(x => x.id === assignmentId);
  const empName = emp ? emp.full_name : "el empleado";
  const shift = currentShifts.find(s => Number(s.id) === currentShiftModalShiftId);
  const shiftName = shift ? shift.name : "esta jornada";

  const confirmed = confirm(`¿Está seguro de que desea quitar a "${empName}" de la jornada "${shiftName}"?\n\nEl empleado quedará desasignado de este turno.`);
  if (!confirmed) return;

  try {
    const res = await fetchWithAuth(`/api/shifts/assignments/${assignmentId}`, {
      method: "DELETE"
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Error al quitar empleado de la jornada", "error");
      return;
    }
    showToast(`Empleado "${empName}" quitado de la jornada exitosamente`, "info");
    await viewShiftEmployees(currentShiftModalShiftId);
    loadShifts();
  } catch (err) {
    console.error("unassignEmployeeFromShift error:", err);
    showToast("Error de conexión al quitar al empleado", "error");
  }
}

function openChangeShiftModal(empId) {
  const emp = currentShiftModalEmployees.find(x => x.employee_id === empId);
  const shift = currentShifts.find(s => Number(s.id) === currentShiftModalShiftId);

  if (!emp || !shift) return;

  const otherShifts = currentShifts.filter(s => s.is_active && Number(s.id) !== currentShiftModalShiftId);
  if (!otherShifts.length) {
    showToast("No hay otras jornadas activas configuradas a las que transferir al empleado.", "error");
    return;
  }

  document.getElementById("change-shift-emp-id").value = emp.employee_id;
  document.getElementById("change-shift-source-shift-id").value = currentShiftModalShiftId;
  document.getElementById("change-shift-emp-name").textContent = `${emp.full_name} (${emp.employee_code || emp.biometric_pin})`;
  document.getElementById("change-shift-current-name").textContent = `${shift.name} (${(shift.entry_time || '').slice(0, 5)} - ${(shift.exit_time || '').slice(0, 5)})`;

  const targetSel = document.getElementById("change-shift-target-id");
  targetSel.innerHTML = otherShifts.map(s => `
    <option value="${s.id}">${escapeHtml(s.name)} (${(s.entry_time || '').slice(0, 5)} - ${(s.exit_time || '').slice(0, 5)})</option>
  `).join("");

  const today = new Date().toISOString().split("T")[0];
  document.getElementById("change-shift-from").value = today;

  openModal("change-shift-modal");
}

async function saveChangeShift(e) {
  e.preventDefault();
  const empId = parseInt(document.getElementById("change-shift-emp-id").value);
  const sourceShiftId = parseInt(document.getElementById("change-shift-source-shift-id").value);
  const targetShiftId = parseInt(document.getElementById("change-shift-target-id").value);
  const effFrom = document.getElementById("change-shift-from").value;
  const empName = document.getElementById("change-shift-emp-name").textContent;

  if (!targetShiftId) {
    showToast("Debe seleccionar la nueva jornada para el empleado", "error");
    return;
  }

  const payload = {
    employee_id: empId,
    shift_id: targetShiftId,
    effective_from: effFrom,
    days_of_week: "1,2,3,4,5,6,7",
    is_active: true,
    replace_previous: true
  };

  try {
    const res = await fetchWithAuth("/api/shifts/assign", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Error al cambiar de jornada al empleado", "error");
      return;
    }
    showToast(`Jornada cambiada exitosamente para ${empName}`, "success");
    closeModal("change-shift-modal");
    await viewShiftEmployees(sourceShiftId);
    loadShifts();
  } catch (err) {
    console.error("saveChangeShift error:", err);
    showToast("Error de conexión al cambiar de jornada", "error");
  }
}

let selectedAssignEmployeeIds = new Set();
let currentAssignFilteredEmployees = [];

function openAssignShiftModal() {
  selectedAssignEmployeeIds.clear();
  const searchInput = document.getElementById("assign-emp-search");
  if (searchInput) searchInput.value = "";
  
  // Poblar desplegable de departamentos en el modal
  const deptSelect = document.getElementById("assign-emp-dept");
  if (deptSelect && currentDepartments) {
    deptSelect.innerHTML = `<option value="">Todos los Deptos.</option>` + 
      currentDepartments.map(d => `<option value="${d.id}">${escapeHtml(d.name)}</option>`).join("");
  }

  // Establecer fecha por defecto a hoy
  const fromEl = document.getElementById("assign-shift-from");
  if (fromEl) fromEl.value = new Date().toISOString().split("T")[0];

  populateShiftDropdowns();
  filterAssignEmployeesList();
  openModal("assign-shift-modal");
}

function filterAssignEmployeesList() {
  const q = (document.getElementById("assign-emp-search")?.value || "").trim().toLowerCase();
  const deptId = document.getElementById("assign-emp-dept")?.value || "";

  let list = currentEmployees || [];

  if (deptId) {
    list = list.filter(e => String(e.department_id || e.department?.id || "") === String(deptId));
  }

  if (q) {
    list = list.filter(e => {
      const name = (e.full_name || "").toLowerCase();
      const code = (e.employee_code || "").toLowerCase();
      const pin = (e.biometric_pin || "").toLowerCase();
      const doc = (e.document_id || "").toLowerCase();
      return name.includes(q) || code.includes(q) || pin.includes(q) || doc.includes(q);
    });
  }

  currentAssignFilteredEmployees = list;
  renderAssignEmployeesTable();
}

function renderAssignEmployeesTable() {
  const tbody = document.getElementById("assign-emp-table-body");
  if (!tbody) return;

  if (!currentAssignFilteredEmployees.length) {
    tbody.innerHTML = `<tr><td colspan="4" class="p-6 text-center text-slate-400 font-sans">No se encontraron empleados coincidentes</td></tr>`;
    updateAssignSelectionUI();
    return;
  }

  tbody.innerHTML = currentAssignFilteredEmployees.map(e => {
    const isChecked = selectedAssignEmployeeIds.has(e.id);
    const deptName = e.department?.name || "Sin depto.";
    return `
      <tr class="hover:bg-slate-50 transition cursor-pointer" onclick="toggleAssignEmployeeCheck(${e.id}, event)">
        <td class="p-2.5 text-center" onclick="event.stopPropagation()">
          <input type="checkbox" value="${e.id}" ${isChecked ? 'checked' : ''} onchange="toggleAssignEmployeeCheck(${e.id})" class="rounded text-zkblue-600 focus:ring-zkblue-500 assign-emp-checkbox">
        </td>
        <td class="p-2.5 font-mono font-bold text-slate-700">${escapeHtml(e.employee_code || e.biometric_pin)}</td>
        <td class="p-2.5 font-sans font-medium text-slate-800">${escapeHtml(e.full_name)}</td>
        <td class="p-2.5 font-sans text-slate-500">${escapeHtml(deptName)}</td>
      </tr>
    `;
  }).join("");

  updateAssignSelectionUI();
}

function toggleAssignEmployeeCheck(empId, event) {
  if (event && (event.target.tagName === 'INPUT' || event.target.closest('input'))) return;
  if (selectedAssignEmployeeIds.has(empId)) {
    selectedAssignEmployeeIds.delete(empId);
  } else {
    selectedAssignEmployeeIds.add(empId);
  }
  const cb = document.querySelector(`.assign-emp-checkbox[value="${empId}"]`);
  if (cb) cb.checked = selectedAssignEmployeeIds.has(empId);
  updateAssignSelectionUI();
}

function selectAllAssignEmployees(select) {
  if (select) {
    currentAssignFilteredEmployees.forEach(e => selectedAssignEmployeeIds.add(e.id));
  } else {
    selectedAssignEmployeeIds.clear();
  }
  renderAssignEmployeesTable();
}

function toggleMasterAssignCheck(checked) {
  selectAllAssignEmployees(checked);
}

function updateAssignSelectionUI() {
  const count = selectedAssignEmployeeIds.size;
  const countEl = document.getElementById("assign-emp-selected-count");
  const submitBtn = document.getElementById("assign-shift-submit-btn");
  const masterCheck = document.getElementById("assign-emp-master-check");

  if (countEl) {
    countEl.textContent = `${count} ${count === 1 ? 'empleado seleccionado' : 'empleados seleccionados'}`;
    countEl.className = count > 0 
      ? "px-2.5 py-1 rounded-full text-xs font-bold bg-sky-100 text-zkblue-800 border border-sky-300" 
      : "px-2.5 py-1 rounded-full text-xs font-bold bg-slate-100 text-slate-500 border border-slate-200";
  }

  if (submitBtn) {
    submitBtn.innerHTML = count > 0 
      ? `<i class="fa-solid fa-user-check"></i> Asignar a ${count} ${count === 1 ? 'Empleado' : 'Empleados'}`
      : `<i class="fa-solid fa-user-check"></i> Asignar Turno`;
  }

  if (masterCheck && currentAssignFilteredEmployees.length) {
    const allFilteredSelected = currentAssignFilteredEmployees.every(e => selectedAssignEmployeeIds.has(e.id));
    masterCheck.checked = allFilteredSelected;
  }
}

async function saveShiftAssignment(e) {
  e.preventDefault();
  const shiftId = parseInt(document.getElementById("assign-shift-id").value);
  const effFrom = document.getElementById("assign-shift-from").value;
  const daysOfWeek = document.getElementById("assign-shift-days").value.trim() || "1,2,3,4,5";
  const selectedIds = Array.from(selectedAssignEmployeeIds);

  if (!shiftId) {
    showToast("Debe seleccionar un turno a asignar.", "error");
    return;
  }
  if (!selectedIds.length) {
    showToast("Debe seleccionar al menos un empleado de la lista para asignarle el turno.", "error");
    return;
  }

  const keepExisting = document.getElementById("assign-shift-keep-existing") ? document.getElementById("assign-shift-keep-existing").checked : true;

  const payload = {
    employee_ids: selectedIds,
    shift_id: shiftId,
    effective_from: effFrom,
    days_of_week: daysOfWeek,
    is_active: true,
    replace_previous: !keepExisting
  };

  try {
    const res = await fetchWithAuth("/api/shifts/assign-bulk", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Error al asignar turno masivamente", "error");
      return;
    }
    showToast(data.message || `Turno asignado exitosamente a ${selectedIds.length} empleados`, "success");
    closeModal("assign-shift-modal");
    loadShifts();
  } catch (err) {
    console.error("saveShiftAssignment error:", err);
    showToast("Error de conexión al procesar la asignación masiva", "error");
  }
}

// =========================================================================
// MARCACIONES CRUDAS Y SUBIDA USB
// =========================================================================
let currentRawLogs = [];
let currentRawLogsPage = 1;
const RAW_LOGS_PER_PAGE = 25;

function setRawDateFilter(preset) {
  const now = new Date();
  const today = now.toISOString().split('T')[0];
  const startEl = document.getElementById("raw-filter-start");
  const endEl = document.getElementById("raw-filter-end");
  if (!startEl || !endEl) return;

  if (preset === 'all_year') {
    startEl.value = `${now.getFullYear()}-01-01`;
    endEl.value = today;
  } else if (preset === 'month') {
    const firstDay = new Date(now.getFullYear(), now.getMonth(), 1).toISOString().split('T')[0];
    startEl.value = firstDay;
    endEl.value = today;
  } else if (preset === 'today') {
    startEl.value = today;
    endEl.value = today;
  } else if (preset === 'all') {
    startEl.value = "";
    endEl.value = "";
  }
  loadRawLogs();
}

async function loadRawLogs() {
  const startEl = document.getElementById("raw-filter-start");
  const endEl = document.getElementById("raw-filter-end");
  const searchEl = document.getElementById("raw-filter-search");
  const empEl = document.getElementById("raw-filter-employee");

  const start = startEl ? startEl.value : "";
  const end = endEl ? endEl.value : "";
  const search = searchEl ? searchEl.value.trim() : "";
  const empId = empEl ? empEl.value : "";

  let url = `/api/raw-logs?limit=5000`;
  if (start) url += `&start_date=${start}`;
  if (end) url += `&end_date=${end}`;
  if (empId) url += `&employee_id=${empId}`;
  if (search) url += `&search=${encodeURIComponent(search)}`;

  try {
    const res = await fetchWithAuth(url);
    if (!res.ok) return;
    currentRawLogs = await res.json();
    currentRawLogsPage = 1;
    renderRawLogsTable();
  } catch (err) {
    console.error(err);
  }
}

function resetRawLogsFilters() {
  const startEl = document.getElementById("raw-filter-start");
  const endEl = document.getElementById("raw-filter-end");
  const searchEl = document.getElementById("raw-filter-search");
  const empEl = document.getElementById("raw-filter-employee");

  if (startEl) startEl.value = "";
  if (endEl) endEl.value = "";
  if (searchEl) searchEl.value = "";
  if (empEl) empEl.value = "";
  loadRawLogs();
}

function renderRawLogsTable() {
  const logs = currentRawLogs || [];
  const countBadge = document.getElementById("raw-logs-count-badge");
  if (countBadge) {
    countBadge.textContent = `${logs.length} marcaciones`;
  }

  const tbody = document.getElementById("raw-logs-table-body");
  if (!tbody) return;

  if (!logs.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="text-center py-6 text-slate-400">Sin marcaciones encontradas para el filtro seleccionado</td></tr>`;
    renderPaginationControls({
      controlsId: "raw-logs-pagination-controls",
      infoId: "raw-logs-pagination-info",
      currentPage: 1,
      totalItems: 0,
      itemsPerPage: RAW_LOGS_PER_PAGE,
      onPageChangeName: "changeRawLogsPage",
      itemName: "marcaciones"
    });
    return;
  }

  const totalLogs = logs.length;
  const totalPages = Math.ceil(totalLogs / RAW_LOGS_PER_PAGE) || 1;
  if (currentRawLogsPage > totalPages) currentRawLogsPage = totalPages;
  if (currentRawLogsPage < 1) currentRawLogsPage = 1;

  const startIdx = (currentRawLogsPage - 1) * RAW_LOGS_PER_PAGE;
  const endIdx = Math.min(startIdx + RAW_LOGS_PER_PAGE, totalLogs);
  const pagedList = logs.slice(startIdx, endIdx);

  const stateMap = {0: "Entrada", 1: "Salida", 2: "Salida Break", 3: "Entrada Break", 4: "Extra In", 5: "Extra Out"};
  const verifyMap = {15: "Rostro (SenseFace)", 1: "Huella", 3: "Clave", 4: "Tarjeta"};
  const diasSemana = ["Domingo", "Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado"];

  tbody.innerHTML = pagedList.map(l => {
    const empName = l.employee ? `${escapeHtml(l.employee.last_name)}, ${escapeHtml(l.employee.first_name)}` : '<span class="text-slate-400 font-normal">Sin Asignar</span>';

    // Formatear y detectar Día de la Semana
    let dayBadge = '<span class="text-slate-400 font-mono text-[11px]">-</span>';
    if (l.timestamp) {
      try {
        const dt = new Date(l.timestamp.includes("T") ? l.timestamp : l.timestamp.replace(" ", "T"));
        if (!isNaN(dt.getTime())) {
          const dayName = diasSemana[dt.getDay()];
          const isWeekend = (dt.getDay() === 0 || dt.getDay() === 6);
          dayBadge = isWeekend
            ? `<span class="inline-flex items-center gap-1 font-bold px-2 py-0.5 rounded text-[11px] bg-amber-50 text-amber-800 border border-amber-200 shadow-2xs">${dayName}</span>`
            : `<span class="inline-flex items-center gap-1 font-semibold px-2 py-0.5 rounded text-[11px] bg-slate-100 text-slate-700 border border-slate-200">${dayName}</span>`;
        }
      } catch (e) {
        dayBadge = '<span class="text-slate-400">-</span>';
      }
    }

    return `
    <tr class="hover:bg-slate-50 transition">
      <td class="py-2.5 px-4 font-mono text-slate-400">#${l.id}</td>
      <td class="py-2.5 px-4 font-mono font-bold text-slate-700">${formatDateTimeClean(l.timestamp)}</td>
      <td class="py-2.5 px-4">${dayBadge}</td>
      <td class="py-2.5 px-4 font-mono text-zkblue-600 font-bold">${escapeHtml(l.user_pin)}</td>
      <td class="py-2.5 px-4 font-semibold text-slate-800">${empName}</td>
      <td class="py-2.5 px-4"><span class="px-2 py-0.5 rounded text-[11px] font-semibold bg-sky-100 text-sky-800">${escapeHtml(stateMap[l.punch_state] || l.punch_state)}</span></td>
      <td class="py-2.5 px-4 text-slate-600">${escapeHtml(verifyMap[l.verify_type] || "Biometría")}</td>
      <td class="py-2.5 px-4 font-mono text-slate-400">${escapeHtml(l.source || '')}</td>
    </tr>
  `;
  }).join("");

  renderPaginationControls({
    controlsId: "raw-logs-pagination-controls",
    infoId: "raw-logs-pagination-info",
    currentPage: currentRawLogsPage,
    totalItems: totalLogs,
    itemsPerPage: RAW_LOGS_PER_PAGE,
    onPageChangeName: "changeRawLogsPage",
    itemName: "marcaciones"
  });
}

function changeRawLogsPage(page) {
  currentRawLogsPage = page;
  renderRawLogsTable();
}

function openUsbUploadModal() { openModal("usb-modal"); }

async function uploadUsbFile(e) {
  e.preventDefault();
  const input = document.getElementById("usb-file-input");
  if (!input.files.length) return;

  const formData = new FormData();
  formData.append("file", input.files[0]);
  showToast("Importando archivo USB...", "info");

  try {
    const res = await fetchWithAuth("/api/raw-logs/import-file", { method: "POST", body: formData });
    if (!res.ok) {
      showToast("Error al importar archivo", "error");
      return;
    }
    const result = await res.json();
    showToast(result.message, "success");
    closeModal("usb-modal");
    loadRawLogs();
    loadDashboardStats();
    loadRecentPunches();
  } catch (err) {
    showToast("Error al subir archivo", "error");
  }
}

// =========================================================================
// MOTOR DE ASISTENCIA Y CÁLCULO
// =========================================================================
async function triggerAttendanceCalculation() {
  const start = document.getElementById("calc-start-date").value;
  const end = document.getElementById("calc-end-date").value;
  if (!start || !end) {
    showToast("Selecciona fechas de inicio y fin", "error");
    return;
  }

  showToast("Procesando reglas de asistencia y turnos...", "info");
  try {
    const res = await fetchWithAuth("/api/attendance/process", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ start_date: start, end_date: end })
    });
    if (!res.ok) {
      showToast("Error en el motor de cálculo", "error");
      return;
    }
    const data = await res.json();
    showToast(data.message, "success");
    loadAttendanceList();
    loadDashboardStats();
  } catch (err) {
    showToast("Error al ejecutar cálculo", "error");
  }
}

let currentAttendanceRecords = [];
let filteredAttendanceRecords = [];
let currentAttendancePage = 1;
const ATTENDANCE_PER_PAGE = 25;

async function loadAttendanceList() {
  const start = document.getElementById("calc-start-date") ? document.getElementById("calc-start-date").value : "";
  const end = document.getElementById("calc-end-date") ? document.getElementById("calc-end-date").value : "";
  const empId = document.getElementById("calc-employee-id") ? document.getElementById("calc-employee-id").value : "";

  let url = "/api/attendance";
  const params = [];
  if (start && end) {
    params.push(`start_date=${start}`);
    params.push(`end_date=${end}`);
  }
  if (empId) {
    params.push(`employee_id=${empId}`);
  }
  if (params.length > 0) {
    url += `?${params.join("&")}`;
  }

  try {
    const res = await fetchWithAuth(url);
    if (!res.ok) return;
    currentAttendanceRecords = await res.json();
    currentAttendancePage = 1;
    filterAttendanceList();
  } catch (err) {
    console.error("loadAttendanceList error:", err);
  }
}

let filterIncompleteOnly = false;

function toggleFilterIncomplete() {
  filterIncompleteOnly = !filterIncompleteOnly;
  const btn = document.getElementById("btn-filter-incomplete");
  if (btn) {
    if (filterIncompleteOnly) {
      const incCount = (currentAttendanceRecords || []).filter(r => r.status === 'missing_punch').length;
      btn.className = "bg-amber-600 ring-2 ring-amber-300 text-white text-xs font-bold px-3 py-1.5 rounded-lg flex items-center gap-1.5 transition shadow";
      btn.innerHTML = `<i class="fa-solid fa-circle-check"></i> Mostrando Incompletos (${incCount})`;
    } else {
      btn.className = "bg-amber-500 hover:bg-amber-600 active:scale-95 text-white text-xs font-bold px-3 py-1.5 rounded-lg flex items-center gap-1.5 transition shadow-xs";
      btn.innerHTML = `<i class="fa-solid fa-triangle-exclamation"></i> Ver Incompletos`;
    }
  }
  filterAttendanceList();
}

function filterAttendanceList() {
  const q = (document.getElementById("attendance-filter-search")?.value || "").toLowerCase().trim();
  const empId = document.getElementById("calc-employee-id")?.value || "";

  let list = currentAttendanceRecords || [];

  if (filterIncompleteOnly) {
    list = list.filter(r => r.status === 'missing_punch');
  }

  if (empId) {
    list = list.filter(r => String(r.employee_id) === String(empId));
  }

  if (q) {
    list = list.filter(r => {
      const emp = r.employee;
      const fullName = emp ? `${emp.last_name} ${emp.first_name}`.toLowerCase() : "";
      const code = emp ? (emp.employee_code || "").toLowerCase() : "";
      const pin = emp ? (emp.biometric_pin || "").toLowerCase() : "";
      const shiftName = (r.shift ? r.shift.name : "").toLowerCase();
      const status = (r.status || "").toLowerCase();
      return fullName.includes(q) || code.includes(q) || pin.includes(q) || shiftName.includes(q) || status.includes(q);
    });
  }

  // Ordenar agrupado por empleado (apellidos y nombres A-Z) y luego cronológicamente por fecha
  list.sort((a, b) => {
    const empA = a.employee ? `${a.employee.last_name} ${a.employee.first_name}`.toLowerCase() : "";
    const empB = b.employee ? `${b.employee.last_name} ${b.employee.first_name}`.toLowerCase() : "";
    if (empA !== empB) {
      return empA.localeCompare(empB);
    }
    return (a.date || "").localeCompare(b.date || "");
  });

  filteredAttendanceRecords = list;
  currentAttendancePage = 1;
  renderAttendanceTable();
}

function changeAttendancePage(page) {
  currentAttendancePage = page;
  renderAttendanceTable();
}

function renderAttendanceTable() {
  const tbody = document.getElementById("attendance-processed-table-body");
  const paginationInfo = document.getElementById("attendance-pagination-info");
  const paginationControls = document.getElementById("attendance-pagination-controls");
  const countBadge = document.getElementById("attendance-count-badge");

  if (!tbody) return;

  const totalRecords = filteredAttendanceRecords.length;
  if (countBadge) {
    countBadge.textContent = `${totalRecords} ${totalRecords === 1 ? 'registro' : 'registros'}`;
  }

  if (!totalRecords) {
    tbody.innerHTML = `<tr><td colspan="15" class="text-center py-6 text-slate-400">Sin asistencias procesadas. Ejecuta "Procesar Asistencia" arriba o ajusta los filtros.</td></tr>`;
    if (paginationInfo) paginationInfo.textContent = "Mostrando 0 de 0 registros";
    if (paginationControls) paginationControls.innerHTML = "";
    return;
  }

  const totalPages = Math.ceil(totalRecords / ATTENDANCE_PER_PAGE) || 1;
  if (currentAttendancePage > totalPages) currentAttendancePage = totalPages;
  if (currentAttendancePage < 1) currentAttendancePage = 1;

  const startIdx = (currentAttendancePage - 1) * ATTENDANCE_PER_PAGE;
  const endIdx = Math.min(startIdx + ATTENDANCE_PER_PAGE, totalRecords);
  const pagedList = filteredAttendanceRecords.slice(startIdx, endIdx);

  const badgeMap = {
    present: "badge-present",
    late: "badge-late",
    absent: "badge-absent",
    missing_punch: "badge-missing",
    leave: "badge-leave",
    holiday: "badge-holiday",
    rest_day: "badge-rest",
    early_departure: "badge-late",
    in_progress: "badge-leave"
  };
  const labelMap = {
    present: "Puntual",
    late: "Atraso",
    absent: "Ausencia",
    missing_punch: "Incompleto",
    leave: "Permiso",
    holiday: "Feriado",
    rest_day: "Descanso",
    early_departure: "Salida anticipada",
    in_progress: "En curso"
  };

  let lastEmpId = null;
  const rowsHtml = [];

  pagedList.forEach(r => {
    const emp = r.employee;
    const currentEmpId = r.employee_id || (emp ? emp.id : null);

    // Encabezado agrupador cuando cambia el empleado
    if (currentEmpId !== lastEmpId) {
      lastEmpId = currentEmpId;
      const deptName = emp && emp.department ? emp.department.name : "";
      rowsHtml.push(`
        <tr class="bg-slate-100/90 border-t-2 border-slate-300 font-sans">
          <td colspan="15" class="py-2 px-4">
            <div class="flex items-center justify-between">
              <div class="flex items-center gap-2">
                <span class="w-6 h-6 rounded-full bg-zkblue-100 text-zkblue-700 flex items-center justify-center text-xs font-bold shadow-xs">
                  <i class="fa-solid fa-user text-[11px]"></i>
                </span>
                <span class="font-bold text-slate-800 text-xs">${emp ? `${escapeHtml(emp.last_name)}, ${escapeHtml(emp.first_name)}` : 'Empleado #' + currentEmpId}</span>
                <span class="font-mono text-[10px] text-slate-500 font-bold bg-white px-2 py-0.5 rounded border border-slate-200">PIN: ${emp ? escapeHtml(emp.biometric_pin) : '-'} | Cód: ${emp ? escapeHtml(emp.employee_code) : '-'}</span>
                ${deptName ? `<span class="text-[10px] font-semibold bg-sky-50 text-zkblue-700 px-2 py-0.5 rounded border border-sky-200">${escapeHtml(deptName)}</span>` : ''}
              </div>
              <span class="text-[10px] font-bold text-slate-400 uppercase tracking-wider">Historial por fecha</span>
            </div>
          </td>
        </tr>
      `);
    }

    const bClass = badgeMap[r.status] || "badge-rest";
    const bText = labelMap[r.status] || (r.status || '').toUpperCase();
    const inTime = r.first_check_in ? r.first_check_in.split("T")[1].substring(0, 8) : "--:--";
    const outTime = r.last_check_out ? r.last_check_out.split("T")[1].substring(0, 8) : "--:--";
    const breakMins = r.break_minutes || 0;
    const regHrs = (r.regular_minutes / 60.0).toFixed(1) + " h";
    
    // Desglose de horas extras
    const ot25Val = r.overtime_25_minutes || 0;
    const ot50Val = r.overtime_50_minutes || 0;
    const ot100Val = r.overtime_100_minutes || 0;
    const ot25Str = ot25Val > 0 ? (ot25Val / 60.0).toFixed(1) + " h" : "-";
    const ot50Str = ot50Val > 0 ? (ot50Val / 60.0).toFixed(1) + " h" : "-";
    const ot100Str = ot100Val > 0 ? (ot100Val / 60.0).toFixed(1) + " h" : "-";
    const totalHrs = (r.total_worked_minutes / 60.0).toFixed(1) + " h";

    // Badge visual de Origen / Motivo
    let originBadge = `<span class="px-2 py-0.5 rounded text-[10px] font-semibold bg-slate-100 text-slate-700">Día Regular</span>`;
    if (r.day_type === 'holiday' || (r.origin_reference && r.origin_reference.startsWith('Feriado'))) {
      originBadge = `<span class="px-2 py-0.5 rounded text-[10px] font-bold bg-amber-100 text-amber-800 border border-amber-300 inline-flex items-center gap-1" title="${escapeHtml(r.origin_reference)}"><i class="fa-solid fa-umbrella-beach text-[9px]"></i> ${escapeHtml(r.origin_reference)}</span>`;
    } else if (r.day_type === 'weekend' || (r.origin_reference && r.origin_reference.startsWith('Fin de Semana'))) {
      originBadge = `<span class="px-2 py-0.5 rounded text-[10px] font-bold bg-sky-100 text-sky-800 border border-sky-300 inline-flex items-center gap-1" title="${escapeHtml(r.origin_reference)}"><i class="fa-solid fa-calendar-week text-[9px]"></i> ${escapeHtml(r.origin_reference)}</span>`;
    }

    const isMissing = r.status === 'missing_punch';
    const rowClass = isMissing 
      ? 'bg-amber-50/80 border-l-4 border-amber-500 hover:bg-amber-100/80 transition'
      : 'hover:bg-slate-50 transition';

    let statusBadgeHtml = `<span class="px-2 py-0.5 rounded text-[11px] font-bold ${bClass}">${bText}</span>`;
    if (isMissing) {
      if (r.first_check_in && !r.last_check_out) {
        statusBadgeHtml = `<span class="px-2 py-0.5 rounded text-[11px] font-extrabold bg-amber-100 text-amber-900 border border-amber-300 inline-flex items-center gap-1 shadow-xs" title="Marcó entrada pero falta la salida"><i class="fa-solid fa-triangle-exclamation text-amber-600"></i> Falta Salida</span>`;
      } else if (!r.first_check_in && r.last_check_out) {
        statusBadgeHtml = `<span class="px-2 py-0.5 rounded text-[11px] font-extrabold bg-amber-100 text-amber-900 border border-amber-300 inline-flex items-center gap-1 shadow-xs" title="Marcó salida pero falta la entrada"><i class="fa-solid fa-triangle-exclamation text-amber-600"></i> Falta Entrada</span>`;
      } else {
        statusBadgeHtml = `<span class="px-2 py-0.5 rounded text-[11px] font-extrabold bg-amber-100 text-amber-900 border border-amber-300 inline-flex items-center gap-1 shadow-xs"><i class="fa-solid fa-triangle-exclamation text-amber-600"></i> Incompleto</span>`;
      }
    }

    const actionBtnHtml = isMissing
      ? `<button onclick="openCorrectionModal(${r.id})" class="px-2.5 py-1 bg-amber-500 hover:bg-amber-600 active:scale-95 text-white font-bold text-xs rounded transition shadow-xs flex items-center gap-1 ml-auto" title="Completar marcación de entrada o salida">
           <i class="fa-solid fa-pen-to-square"></i> Completar
         </button>`
      : `<button onclick="openCorrectionModal(${r.id})" class="px-2 py-1 bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs rounded transition" title="Corregir">
           Corregir
         </button>`;

    rowsHtml.push(`
      <tr class="${rowClass}">
        <td class="py-2.5 px-3 font-mono font-bold text-slate-700">${r.date}</td>
        <td class="py-2.5 px-3 font-semibold text-slate-800">${emp ? `${escapeHtml(emp.last_name)}, ${escapeHtml(emp.first_name)}` : 'N/A'}</td>
        <td class="py-2.5 px-3">${originBadge}</td>
        <td class="py-2.5 px-3 text-slate-600">${r.shift ? escapeHtml(r.shift.name) : 'N/A'}</td>
        <td class="py-2.5 px-2 font-mono ${r.late_minutes > 0 ? 'text-amber-600 font-bold' : 'text-slate-700'}">${inTime}</td>
        <td class="py-2.5 px-2 font-mono ${r.early_departure_minutes > 0 ? 'text-amber-600 font-bold' : 'text-slate-700'}">${outTime}</td>
        <td class="py-2.5 px-2 font-semibold text-slate-600">${breakMins > 0 ? `${breakMins} min` : '-'}</td>
        <td class="py-2.5 px-2 font-bold text-slate-800">${regHrs}</td>
        <td class="py-2.5 px-2 font-bold ${ot25Val > 0 ? 'text-indigo-600' : 'text-slate-400'}">${ot25Str}</td>
        <td class="py-2.5 px-2 font-bold ${ot50Val > 0 ? 'text-amber-600' : 'text-slate-400'}">${ot50Str}</td>
        <td class="py-2.5 px-2 font-bold ${ot100Val > 0 ? 'text-rose-600 font-extrabold' : 'text-slate-400'}">${ot100Str}</td>
        <td class="py-2.5 px-2 font-extrabold text-emerald-700">${totalHrs}</td>
        <td class="py-2.5 px-2 font-bold ${r.late_minutes > 0 ? 'text-amber-600' : 'text-slate-400'}">${r.late_minutes > 0 ? `${r.late_minutes} min` : '-'}</td>
        <td class="py-2.5 px-3">
          ${statusBadgeHtml}
          ${r.is_manually_corrected ? '<span class="text-[10px] text-amber-600 block font-medium"><i class="fa-solid fa-pen"></i> Auditado</span>' : ''}
        </td>
        <td class="py-2.5 px-3 text-right">
          ${actionBtnHtml}
        </td>
      </tr>
    `);
  });

  tbody.innerHTML = rowsHtml.join("");

  renderPaginationControls({
    controlsId: "attendance-pagination-controls",
    infoId: "attendance-pagination-info",
    currentPage: currentAttendancePage,
    totalItems: totalRecords,
    itemsPerPage: ATTENDANCE_PER_PAGE,
    onPageChangeName: "changeAttendancePage",
    itemName: "registros"
  });
}

let currentCorrectionRecord = null;

function openCorrectionModal(recordId, fallbackMeta = null) {
  document.getElementById("correction-form").reset();
  document.getElementById("corr-record-id").value = recordId;

  let rec = (currentAttendanceRecords || []).find(x => x.id === recordId) || (filteredAttendanceRecords || []).find(x => x.id === recordId);
  
  if (!rec && fallbackMeta) {
    rec = {
      id: fallbackMeta.id,
      employee: {
        id: fallbackMeta.employee_id,
        first_name: fallbackMeta.employee_first_name,
        last_name: fallbackMeta.employee_last_name,
        biometric_pin: fallbackMeta.employee_pin
      },
      date: fallbackMeta.date,
      first_check_in: fallbackMeta.first_check_in,
      last_check_out: fallbackMeta.last_check_out,
      shift: {
        id: fallbackMeta.shift_id,
        name: fallbackMeta.shift_name,
        entry_time: fallbackMeta.shift_entry,
        exit_time: fallbackMeta.shift_exit,
        is_overnight: fallbackMeta.is_overnight
      },
      status: fallbackMeta.status
    };
  } else if (!rec && currentReportData && currentReportData.row_metadata) {
    const found = currentReportData.row_metadata.find(m => m && m.id === recordId);
    if (found) {
      rec = {
        id: found.id,
        employee: {
          id: found.employee_id,
          first_name: found.employee_first_name,
          last_name: found.employee_last_name,
          biometric_pin: found.employee_pin
        },
        date: found.date,
        first_check_in: found.first_check_in,
        last_check_out: found.last_check_out,
        shift: {
          id: found.shift_id,
          name: found.shift_name,
          entry_time: found.shift_entry,
          exit_time: found.shift_exit,
          is_overnight: found.is_overnight
        },
        status: found.status
      };
    }
  }

  currentCorrectionRecord = rec;

  const emp = rec ? rec.employee : null;
  const empName = emp ? `${escapeHtml(emp.last_name || '')}, ${escapeHtml(emp.first_name || '')} (PIN: ${escapeHtml(emp.biometric_pin || '-')})` : `Registro #${recordId}`;
  document.getElementById("corr-emp-name").textContent = empName;
  document.getElementById("corr-record-date").textContent = rec ? rec.date : "--";
  document.getElementById("corr-shift-name").textContent = rec && rec.shift ? rec.shift.name : "Turno Regular";

  const inTime = rec && rec.first_check_in ? (rec.first_check_in.includes("T") ? rec.first_check_in.split("T")[1].substring(0, 8) : (rec.first_check_in.split(" ")[1]?.substring(0, 8) || rec.first_check_in)) : "--:--";
  const outTime = rec && rec.last_check_out ? (rec.last_check_out.includes("T") ? rec.last_check_out.split("T")[1].substring(0, 8) : (rec.last_check_out.split(" ")[1]?.substring(0, 8) || rec.last_check_out)) : "--:--";
  document.getElementById("corr-in-detected").textContent = inTime;
  document.getElementById("corr-out-detected").textContent = outTime;

  const fieldSel = document.getElementById("corr-field");
  const hasIn = rec && rec.first_check_in;
  const hasOut = rec && rec.last_check_out;

  if (!hasIn && !hasOut) {
    fieldSel.value = "both";
    const bothInDate = document.getElementById("corr-both-in-date");
    const bothOutDate = document.getElementById("corr-both-out-date");
    const bothInTime = document.getElementById("corr-both-in-time");
    const bothOutTime = document.getElementById("corr-both-out-time");
    if (bothInDate) bothInDate.value = rec ? rec.date : "";
    if (bothInTime) bothInTime.value = "";
    if (bothOutTime) bothOutTime.value = "";
    if (bothOutDate) {
      if (rec && rec.shift && rec.shift.is_overnight) {
        const d = new Date(rec.date + "T00:00:00");
        d.setDate(d.getDate() + 1);
        const yyyy = d.getFullYear();
        const mm = String(d.getMonth() + 1).padStart(2, "0");
        const dd = String(d.getDate()).padStart(2, "0");
        bothOutDate.value = `${yyyy}-${mm}-${dd}`;
      } else {
        bothOutDate.value = rec ? rec.date : "";
      }
    }
  } else if (hasIn && !hasOut) {
    fieldSel.value = "last_check_out";
  } else if (!hasIn && hasOut) {
    fieldSel.value = "first_check_in";
  } else {
    fieldSel.value = "last_check_out";
  }

  // Si es turno rotativo/nocturno (cruce de medianoche) y falta la salida, pre-cargar el Día Siguiente (+1)
  const isOvernight = rec && rec.shift && rec.shift.is_overnight;
  if (isOvernight && fieldSel.value === "last_check_out") {
    setCorrDateNextDay();
  } else {
    setCorrDateSameDay();
  }

  onCorrectionFieldChange();
  openModal("correction-modal");
}

function openReportCorrectionModal(recordId) {
  let meta = null;
  if (currentReportData && currentReportData.row_metadata) {
    meta = currentReportData.row_metadata.find(m => m && m.id === recordId);
  }
  openCorrectionModal(recordId, meta);
}

function onCorrectionFieldChange() {
  const f = document.getElementById("corr-field").value;
  const dtBlock = document.getElementById("corr-datetime-block");
  const bothBlock = document.getElementById("corr-both-block");
  const genBlock = document.getElementById("corr-generic-block");
  const dateIn = document.getElementById("corr-date-input");
  const timeIn = document.getElementById("corr-time-input");
  const bothInDate = document.getElementById("corr-both-in-date");
  const bothInTime = document.getElementById("corr-both-in-time");
  const bothOutDate = document.getElementById("corr-both-out-date");
  const bothOutTime = document.getElementById("corr-both-out-time");
  const genIn = document.getElementById("corr-new-value");
  const submitBtn = document.querySelector("#correction-form button[type='submit']");

  if (f === "both") {
    if (dtBlock) dtBlock.classList.add("hidden");
    if (bothBlock) bothBlock.classList.remove("hidden");
    if (genBlock) genBlock.classList.add("hidden");
    if (dateIn) dateIn.required = false;
    if (timeIn) timeIn.required = false;
    if (bothInDate) bothInDate.required = true;
    if (bothInTime) bothInTime.required = true;
    if (bothOutDate) bothOutDate.required = true;
    if (bothOutTime) bothOutTime.required = true;
    if (genIn) genIn.required = false;
    if (submitBtn) submitBtn.innerHTML = '<i class="fa-solid fa-floppy-disk"></i> Registrar Jornada y Calcular';
  } else if (f === "first_check_in" || f === "last_check_out") {
    if (dtBlock) dtBlock.classList.remove("hidden");
    if (bothBlock) bothBlock.classList.add("hidden");
    if (genBlock) genBlock.classList.add("hidden");
    if (dateIn) dateIn.required = true;
    if (timeIn) timeIn.required = true;
    if (bothInDate) bothInDate.required = false;
    if (bothInTime) bothInTime.required = false;
    if (bothOutDate) bothOutDate.required = false;
    if (bothOutTime) bothOutTime.required = false;
    if (genIn) genIn.required = false;
    if (submitBtn) submitBtn.innerHTML = '<i class="fa-solid fa-floppy-disk"></i> Guardar y Recalcular Asistencia';

    // Hora sugerida por defecto
    if (!timeIn.value && currentCorrectionRecord && currentCorrectionRecord.shift) {
      if (f === "last_check_out" && currentCorrectionRecord.shift.exit_time) {
        timeIn.value = currentCorrectionRecord.shift.exit_time.substring(0, 8);
      } else if (f === "first_check_in" && currentCorrectionRecord.shift.entry_time) {
        timeIn.value = currentCorrectionRecord.shift.entry_time.substring(0, 8);
      }
    } else if (!timeIn.value) {
      timeIn.value = (f === "last_check_out") ? "17:00:00" : "08:00:00";
    }
  } else {
    if (dtBlock) dtBlock.classList.add("hidden");
    if (bothBlock) bothBlock.classList.add("hidden");
    if (genBlock) genBlock.classList.remove("hidden");
    if (dateIn) dateIn.required = false;
    if (timeIn) timeIn.required = false;
    if (bothInDate) bothInDate.required = false;
    if (bothInTime) bothInTime.required = false;
    if (bothOutDate) bothOutDate.required = false;
    if (bothOutTime) bothOutTime.required = false;
    if (genIn) genIn.required = true;
    if (submitBtn) submitBtn.innerHTML = '<i class="fa-solid fa-floppy-disk"></i> Guardar Corrección';
  }
}

function setCorrBothOutDateSameDay() {
  const inDate = document.getElementById("corr-both-in-date")?.value;
  if (inDate) {
    document.getElementById("corr-both-out-date").value = inDate;
  } else if (currentCorrectionRecord && currentCorrectionRecord.date) {
    document.getElementById("corr-both-out-date").value = currentCorrectionRecord.date;
  }
}

function setCorrBothOutDateNextDay() {
  const baseDate = document.getElementById("corr-both-in-date")?.value || (currentCorrectionRecord ? currentCorrectionRecord.date : null);
  if (!baseDate) return;
  const d = new Date(baseDate + "T00:00:00");
  d.setDate(d.getDate() + 1);
  const yyyy = d.getFullYear();
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  document.getElementById("corr-both-out-date").value = `${yyyy}-${mm}-${dd}`;
}

function setCorrDateSameDay() {
  if (!currentCorrectionRecord) return;
  document.getElementById("corr-date-input").value = currentCorrectionRecord.date;
}

function setCorrDateNextDay() {
  if (!currentCorrectionRecord || !currentCorrectionRecord.date) return;
  const d = new Date(currentCorrectionRecord.date + "T00:00:00");
  d.setDate(d.getDate() + 1);
  const yyyy = d.getFullYear();
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  document.getElementById("corr-date-input").value = `${yyyy}-${mm}-${dd}`;
}

function suggestShiftTime() {
  if (!currentCorrectionRecord || !currentCorrectionRecord.shift) return;
  const f = document.getElementById("corr-field").value;
  const timeIn = document.getElementById("corr-time-input");
  if (!timeIn) return;
  if (f === "first_check_in" && currentCorrectionRecord.shift.entry_time) {
    timeIn.value = currentCorrectionRecord.shift.entry_time.substring(0, 8);
  } else if (f === "last_check_out" && currentCorrectionRecord.shift.exit_time) {
    timeIn.value = currentCorrectionRecord.shift.exit_time.substring(0, 8);
  }
}

function setQuickReason(text) {
  const reasonEl = document.getElementById("corr-reason");
  if (reasonEl) reasonEl.value = text;
}

async function submitCorrection(e) {
  e.preventDefault();
  const field = document.getElementById("corr-field").value;
  let newVal = "";

  if (field === "first_check_in" || field === "last_check_out") {
    const dVal = document.getElementById("corr-date-input").value;
    const tVal = document.getElementById("corr-time-input").value;
    if (!dVal || !tVal) {
      showToast("Por favor ingresa la fecha y la hora completa", "warning");
      return;
    }
    const tFormatted = tVal.length === 5 ? tVal + ":00" : tVal;
    newVal = `${dVal}T${tFormatted}`;
  } else if (field === "both") {
    const dInVal = document.getElementById("corr-both-in-date").value;
    const tInVal = document.getElementById("corr-both-in-time").value;
    const dOutVal = document.getElementById("corr-both-out-date").value;
    const tOutVal = document.getElementById("corr-both-out-time").value;
    if (!dInVal || !tInVal || !dOutVal || !tOutVal) {
      showToast("Por favor ingresa fecha y hora de entrada y salida", "warning");
      return;
    }
    const tInFormatted = tInVal.length === 5 ? tInVal + ":00" : tInVal;
    const tOutFormatted = tOutVal.length === 5 ? tOutVal + ":00" : tOutVal;

    const dtIn = new Date(`${dInVal}T${tInFormatted}`);
    const dtOut = new Date(`${dOutVal}T${tOutFormatted}`);
    if (isNaN(dtIn.getTime()) || isNaN(dtOut.getTime())) {
      showToast("Formato de fecha u hora no válido", "error");
      return;
    }
    if (dtOut <= dtIn) {
      showToast("La hora de salida debe ser posterior a la de entrada. Para turnos de noche, pulse 'Día Siguiente (+1)'.", "warning");
      return;
    }
    newVal = `${dInVal}T${tInFormatted}|${dOutVal}T${tOutFormatted}`;
  } else {
    newVal = document.getElementById("corr-new-value").value.trim();
  }

  const payload = {
    attendance_processed_id: parseInt(document.getElementById("corr-record-id").value),
    field_changed: field,
    new_value: newVal,
    reason: document.getElementById("corr-reason").value.trim()
  };

  try {
    const res = await fetchWithAuth("/api/attendance/correct", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      showToast(errData.detail || "Error al registrar corrección", "error");
      return;
    }
    showToast("Marcación completada y jornada recalculada exitosamente", "success");
    closeModal("correction-modal");
    
    // Si la tabla de Reportes está visible o tiene datos cargados, refrescar el reporte automáticamente
    if (currentReportData && document.getElementById("report-preview-tbody")) {
      previewReport();
    }
    loadAttendanceList();
    loadDashboardStats();
  } catch (err) {
    showToast("Error de conexión al guardar corrección", "error");
  }
}

// =========================================================================
// REPORTES
// =========================================================================
let currentReportData = null;

function onReportDepartmentChange() {
  const deptId = document.getElementById("report-department-select")?.value;
  const repEmpSel = document.getElementById("report-employee-select");
  if (!repEmpSel) return;

  const prevRep = repEmpSel.value;
  // Filtrar estrictamente solo empleados activos
  let emps = (currentEmployees || []).filter(e => e.is_active !== false);
  if (deptId) {
    emps = emps.filter(e => String(e.department_id) === String(deptId));
  }
  repEmpSel.innerHTML = `<option value="">Todos los Empleados${deptId ? ' del Depto.' : ' Activos'}</option>` +
    emps.map(e => `<option value="${e.id}">${escapeHtml(e.last_name)}, ${escapeHtml(e.first_name)} (${escapeHtml(e.employee_code)})</option>`).join("");
  if (prevRep && emps.some(e => String(e.id) === String(prevRep))) {
    repEmpSel.value = prevRep;
  }
}

async function previewReport() {
  const type = document.getElementById("report-type-select").value;
  const start = document.getElementById("report-start-date").value;
  const end = document.getElementById("report-end-date").value;
  const dept = document.getElementById("report-department-select").value;
  const empId = document.getElementById("report-employee-select") ? document.getElementById("report-employee-select").value : "";

  if (!start || !end) {
    showToast("Selecciona el rango de fechas", "error");
    return;
  }

  let url = `/api/reports/preview?type=${type}&start_date=${start}&end_date=${end}`;
  if (dept) url += `&department_id=${dept}`;
  if (empId) url += `&employee_id=${empId}`;

  showToast("Generando vista previa...", "info");
  try {
    const res = await fetchWithAuth(url);
    if (!res.ok) {
      showToast("Error al cargar reporte", "error");
      return;
    }
    currentReportData = await res.json();
    (currentReportData.warnings || []).forEach(w => showToast(w, "info"));
    document.getElementById("report-preview-title").textContent = currentReportData.title;
    renderReportPreviewTable();
    showToast("Reporte listo para exportar", "success");
  } catch (err) {
    showToast("Fallo al obtener reporte", "error");
  }
}

function renderReportPreviewTable(filterQuery = "") {
  if (!currentReportData) return;
  const data = currentReportData;
  const thead = document.getElementById("report-preview-thead");
  const tbody = document.getElementById("report-preview-tbody");
  const countBadge = document.getElementById("report-preview-count");

  // Render thead principal de la tabla con distinción visual para Feriado 100%
  thead.innerHTML = `<tr>${data.headers.map(h => {
    const isHoliday = h.toLowerCase().includes("feriado");
    return `<th class="py-2.5 px-3 border-b text-center ${isHoliday ? 'bg-amber-100 text-amber-900 border-amber-300 font-extrabold shadow-inner' : ''}">${isHoliday ? '<i class="fa-solid fa-star text-amber-600 mr-1"></i>' : ''}${escapeHtml(h)}</th>`;
  }).join("")}</tr>`;

  const hasRowMinutes = Array.isArray(data.row_minutes) && data.row_minutes.length === (data.rows || []).length && data.row_minutes.length > 0;
  let items = (data.rows || []).map((r, i) => ({
    values: r,
    meta: (data.row_metadata && data.row_metadata[i]) ? data.row_metadata[i] : null,
    minutes: hasRowMinutes ? data.row_minutes[i] : null
  }));
  const q = (filterQuery || (document.getElementById("report-filter-search")?.value || "")).toLowerCase().trim();
  if (q) {
    items = items.filter(it => it.values.some(cell => String(cell || "").toLowerCase().includes(q)));
  }

  if (countBadge) {
    countBadge.textContent = `${items.length} ${items.length === 1 ? 'registro' : 'registros'}`;
  }

  if (!items.length) {
    tbody.innerHTML = `<tr><td colspan="${data.headers.length}" class="text-center py-6 text-slate-400">Sin datos en el rango seleccionado</td></tr>`;
    return;
  }

  // Detectar columnas relevantes para resumen y resaltado de incompletos
  const headersLower = data.headers.map(h => String(h || "").toLowerCase());
  const empIdx = headersLower.findIndex(h => h.includes("empleado"));
  const ext25Idx = headersLower.findIndex(h => h.includes("25%"));
  const ext50Idx = headersLower.findIndex(h => h.includes("50%"));
  const ext100Idx = headersLower.findIndex(h => h.includes("100%") && !h.includes("feriado"));
  const holidayIdx = headersLower.findIndex(h => h.includes("feriado"));
  const totalIdx = headersLower.findIndex(h => h.includes("total hora") || h.includes("total horas"));
  let normalIdx = headersLower.findIndex(h => h.includes("horas normal") || h.includes("horas reg") || h.includes("hora salida"));
  if (normalIdx === -1 && ext25Idx > 0) normalIdx = ext25Idx - 1;

  const statusIdx = headersLower.findIndex(h => h === "estado" || h.includes("estado actual") || h.includes("tipo incidencia"));
  const entradaIdx = headersLower.findIndex(h => h === "entrada" || h.includes("hora entrada") || h.includes("marcación entrada"));
  const salidaIdx = headersLower.findIndex(h => h === "salida" || h.includes("hora salida") || h.includes("marcación salida"));

  if (countBadge) {
    const totalIncomplete = items.filter(it => {
      const r = it.values;
      const s = (statusIdx !== -1 && statusIdx < r.length) ? String(r[statusIdx] || "").toUpperCase() : "";
      if (s === "MISSING_PUNCH" || s.includes("INCOMPLETO") || s.includes("FALTA MARCACIÓN")) return true;
      if (entradaIdx !== -1 && salidaIdx !== -1 && entradaIdx < r.length && salidaIdx < r.length) {
        const e = String(r[entradaIdx] || "").trim();
        const so = String(r[salidaIdx] || "").trim();
        const hasE = (e && e !== "--:--" && e !== "-");
        const hasS = (so && so !== "--:--" && so !== "-");
        return (hasE && !hasS) || (!hasE && hasS);
      }
      return false;
    }).length;

    countBadge.innerHTML = `${items.length} ${items.length === 1 ? 'registro' : 'registros'}${totalIncomplete > 0 ? ` &bull; <span class="text-amber-800 font-extrabold bg-amber-100 px-2 py-0.5 rounded-full border border-amber-300 inline-flex items-center gap-1 shadow-xs"><i class="fa-solid fa-triangle-exclamation text-amber-600"></i> ${totalIncomplete} incompletos</span>` : ''}`;
  }

  const hasSummary = (empIdx !== -1 && ext50Idx !== -1 && normalIdx !== -1);

  function parseHrs(val) {
    if (!val || val === "-") return 0.0;
    const s = String(val).replace(/hrs|hr/gi, "").trim();
    const f = parseFloat(s);
    return isNaN(f) ? 0.0 : f;
  }

  function fmtHrs(val) {
    const r = Math.round(val * 100) / 100;
    return (r === Math.floor(r)) ? String(Math.floor(r)) : String(parseFloat(r.toFixed(2)));
  }

  let empSums = { ot25: 0.0, ot50: 0.0, ot100: 0.0, holiday: 0.0 };

  function renderSummaryRowHtml() {
    if (!hasSummary) return "";
    // Regla de empresa: absorción total de horas 25% en 50%
    const total50 = empSums.ot50 + empSums.ot25;
    const totalHE = total50 + empSums.ot100 + empSums.holiday;
    let cells = "";
    for (let c = 0; c < data.headers.length; c++) {
      if (c === normalIdx) {
        cells += `<td class="py-2 px-3 border border-slate-400 text-center font-bold bg-slate-100 text-slate-800 text-xs">Total HE</td>`;
      } else if (c === ext25Idx) {
        cells += `<td class="py-2 px-3 border border-slate-400 text-center font-bold bg-white text-slate-800 text-xs">0</td>`;
      } else if (c === ext50Idx) {
        cells += `<td class="py-2 px-3 border border-slate-400 text-center font-bold bg-white text-slate-800 text-xs">${fmtHrs(total50)}</td>`;
      } else if (c === ext100Idx) {
        cells += `<td class="py-2 px-3 border border-slate-400 text-center font-bold bg-white text-slate-800 text-xs">${fmtHrs(empSums.ot100)}</td>`;
      } else if (c === holidayIdx) {
        cells += `<td class="py-2 px-3 border border-slate-400 text-center font-bold bg-white text-slate-800 text-xs">${fmtHrs(empSums.holiday)}</td>`;
      } else if (c === totalIdx) {
        cells += `<td class="py-2 px-3 border-2 border-yellow-500 text-center font-black bg-yellow-300 text-yellow-950 text-xs shadow-sm">${fmtHrs(totalHE)}</td>`;
      } else {
        cells += `<td class="py-2 px-3 border-0 bg-transparent"></td>`;
      }
    }
    return `<tr class="bg-slate-50/50 border-b-2 border-slate-300">${cells}</tr>`;
  }

  let lastEmp = null;
  const htmlRows = [];

  items.forEach(item => {
    const r = item.values;
    const meta = item.meta;
    const metaId = (meta && meta.id) ? meta.id : null;

    if (empIdx !== -1) {
      const currentEmp = r[empIdx];
      if (currentEmp && currentEmp !== lastEmp) {
        const isSubsequent = (lastEmp !== null);
        if (isSubsequent && hasSummary) {
          htmlRows.push(renderSummaryRowHtml());
          empSums = { ot25: 0.0, ot50: 0.0, ot100: 0.0, holiday: 0.0 };
        }
        lastEmp = currentEmp;
        htmlRows.push(`
          <tr class="bg-slate-100/95 border-t-2 border-slate-300 font-sans">
            <td colspan="${data.headers.length}" class="py-2.5 px-4 bg-slate-100">
              <div class="flex items-center justify-between">
                <div class="flex items-center gap-2">
                  <span class="w-6 h-6 rounded-full bg-zkblue-100 text-zkblue-700 flex items-center justify-center text-xs font-bold shadow-xs">
                    <i class="fa-solid fa-user text-[11px]"></i>
                  </span>
                  <span class="font-bold text-slate-800 text-xs">${escapeHtml(currentEmp)}</span>
                </div>
                <span class="text-[10px] font-bold text-slate-400 uppercase tracking-wider">Historial por fecha</span>
              </div>
            </td>
          </tr>
        `);

        // A partir del segundo colaborador, colocamos la fila de encabezados completa
        if (isSubsequent) {
          htmlRows.push(`
            <tr class="bg-slate-100 text-slate-700 text-xs font-bold uppercase tracking-wider border-y-2 border-slate-300 shadow-xs">
              ${data.headers.map(h => {
                const isHoliday = h.toLowerCase().includes("feriado");
                return `<th class="py-2.5 px-3 border-b text-center ${isHoliday ? 'bg-amber-100 text-amber-900 border-amber-300 font-extrabold shadow-inner' : ''}">${isHoliday ? '<i class="fa-solid fa-star text-amber-600 mr-1"></i>' : ''}${escapeHtml(h)}</th>`;
              }).join("")}
            </tr>
          `);
        }
      }
    }

    if (hasSummary) {
      if (item.minutes) {
        // Totales exactos desde minutos (sin acumular redondeos de 0.1 h por fila)
        empSums.ot50 += (item.minutes.ot_50 || 0) / 60.0;
        empSums.ot100 += (item.minutes.ot_100 || 0) / 60.0;
        empSums.holiday += (item.minutes.holiday || 0) / 60.0;
      } else {
        if (ext25Idx !== -1 && ext25Idx < r.length) empSums.ot25 += parseHrs(r[ext25Idx]);
        if (ext50Idx !== -1 && ext50Idx < r.length) empSums.ot50 += parseHrs(r[ext50Idx]);
        if (ext100Idx !== -1 && ext100Idx < r.length) empSums.ot100 += parseHrs(r[ext100Idx]);
        if (holidayIdx !== -1 && holidayIdx < r.length) empSums.holiday += parseHrs(r[holidayIdx]);
      }
    }

    // Detección universal de marcación incompleta (solo 1 registro de entrada/salida)
    const statusVal = (statusIdx !== -1 && statusIdx < r.length) ? String(r[statusIdx] || "").toUpperCase() : "";
    let isIncomplete = (statusVal === "MISSING_PUNCH" || statusVal.includes("INCOMPLETO") || statusVal.includes("FALTA MARCACIÓN"));
    if (!isIncomplete) {
      isIncomplete = r.some(c => String(c).toUpperCase() === "MISSING_PUNCH" || String(c).toUpperCase().includes("INCOMPLETO"));
    }
    if (!isIncomplete && entradaIdx !== -1 && salidaIdx !== -1 && entradaIdx < r.length && salidaIdx < r.length) {
      const eVal = String(r[entradaIdx] || "").trim();
      const sVal = String(r[salidaIdx] || "").trim();
      const hasIn = (eVal && eVal !== "--:--" && eVal !== "-");
      const hasOut = (sVal && sVal !== "--:--" && sVal !== "-");
      if ((hasIn && !hasOut) || (!hasIn && hasOut)) {
        isIncomplete = true;
      }
    }

    const trClass = isIncomplete
      ? "hover:bg-amber-200/80 transition"
      : "hover:bg-slate-50 transition";
    const trStyle = isIncomplete ? 'style="background-color: #fef08a !important; border-left: 5px solid #d97706 !important;"' : '';
    const tdStyle = isIncomplete ? 'style="background-color: #fef08a !important;"' : '';

    htmlRows.push(`
      <tr class="${trClass}" ${trStyle}>
        ${r.map((val, idx) => {
          const headerName = data.headers[idx] || "";
          const isDateOrCode = (idx === 0 || idx === 1);
          const isHolidayCol = headerName.toLowerCase().includes("feriado");
          
          let cellContent = escapeHtml(val);
          if (ext25Idx !== -1 && idx === ext25Idx) {
            cellContent = "-";
          } else if (ext50Idx !== -1 && idx === ext50Idx) {
            const raw50 = parseHrs(val);
            const raw25 = (ext25Idx !== -1 && ext25Idx < r.length) ? parseHrs(r[ext25Idx]) : 0;
            const merged50 = raw50 + raw25;
            cellContent = merged50 > 0 ? `${fmtHrs(merged50)} hrs` : "-";
          } else if (isHolidayCol && val && val !== "-" && val !== "0.0 hrs" && val !== "0 hrs") {
            cellContent = `<span class="inline-flex items-center gap-1 font-bold px-2 py-0.5 rounded-full text-[11px] bg-amber-100 text-amber-900 border border-amber-300 shadow-xs"><i class="fa-solid fa-star text-[9px] text-amber-600"></i> ${escapeHtml(val)}</span>`;
          } else if (isIncomplete) {
            const isStatusCol = (statusIdx !== -1 && idx === statusIdx) || String(val).toUpperCase() === "MISSING_PUNCH";
            if (isStatusCol) {
              if (metaId) {
                cellContent = `<button type="button" onclick="openReportCorrectionModal(${metaId})" class="inline-flex items-center gap-1.5 font-black px-2.5 py-1 rounded text-[11px] bg-amber-400 hover:bg-amber-500 text-amber-950 border border-amber-600 shadow-xs cursor-pointer transition transform hover:scale-105 active:scale-95" title="Clic para corregir o completar esta marcación"><i class="fa-solid fa-pen-to-square text-amber-900"></i> INCOMPLETO <i class="fa-solid fa-arrow-up-right-from-square text-[9px] opacity-75"></i></button>`;
              } else {
                cellContent = `<span class="inline-flex items-center gap-1.5 font-black px-2.5 py-1 rounded text-[11px] bg-amber-300 text-amber-950 border border-amber-500 shadow-sm" title="Solo tiene una marcada registrada. No se puede calcular el valor de horas."><i class="fa-solid fa-triangle-exclamation text-amber-800"></i> INCOMPLETO</span>`;
              }
            } else if (salidaIdx !== -1 && idx === salidaIdx && (val === "--:--" || val === "-")) {
              if (metaId) {
                cellContent = `<button type="button" onclick="openReportCorrectionModal(${metaId})" class="inline-flex items-center gap-1 text-[11px] font-black text-amber-950 bg-amber-200 hover:bg-amber-300 px-2.5 py-0.5 rounded border border-amber-500 shadow-xs cursor-pointer transition hover:border-amber-700 active:scale-95" title="Marcó entrada pero falta la salida. Clic para registrar la salida"><i class="fa-solid fa-plus-circle text-amber-800"></i> Falta Salida <i class="fa-solid fa-arrow-right text-[9px] opacity-70"></i></button>`;
              } else {
                cellContent = `<span class="inline-flex items-center gap-1 text-[11px] font-extrabold text-amber-950 bg-amber-200/90 px-2 py-0.5 rounded border border-amber-400" title="Marcó entrada pero falta la salida"><i class="fa-solid fa-xmark text-amber-800"></i> Falta Salida</span>`;
              }
            } else if (entradaIdx !== -1 && idx === entradaIdx && (val === "--:--" || val === "-")) {
              if (metaId) {
                cellContent = `<button type="button" onclick="openReportCorrectionModal(${metaId})" class="inline-flex items-center gap-1 text-[11px] font-black text-amber-950 bg-amber-200 hover:bg-amber-300 px-2.5 py-0.5 rounded border border-amber-500 shadow-xs cursor-pointer transition hover:border-amber-700 active:scale-95" title="Marcó salida pero falta la entrada. Clic para registrar la entrada"><i class="fa-solid fa-plus-circle text-amber-800"></i> Falta Entrada <i class="fa-solid fa-arrow-right text-[9px] opacity-70"></i></button>`;
              } else {
                cellContent = `<span class="inline-flex items-center gap-1 text-[11px] font-extrabold text-amber-950 bg-amber-200/90 px-2 py-0.5 rounded border border-amber-400" title="Marcó salida pero falta la entrada"><i class="fa-solid fa-xmark text-amber-800"></i> Falta Entrada</span>`;
              }
            }
          } else if (metaId) {
            const isStatusCol = (statusIdx !== -1 && idx === statusIdx);
            if (isStatusCol && String(val).toUpperCase() === "ABSENT") {
              cellContent = `<button type="button" onclick="openReportCorrectionModal(${metaId})" class="inline-flex items-center gap-1.5 font-bold px-2 py-0.5 rounded text-[11px] bg-slate-100 hover:bg-slate-200 text-slate-700 hover:text-slate-900 border border-slate-300 shadow-2xs cursor-pointer transition active:scale-95" title="Clic para registrar jornada completa manualmente"><i class="fa-solid fa-pen text-[9px] text-slate-500"></i> ABSENT <i class="fa-solid fa-plus text-[9px] text-zkblue-600"></i></button>`;
            } else if ((idx === entradaIdx || idx === salidaIdx) && (val === "--:--" || val === "-")) {
              cellContent = `<button type="button" onclick="openReportCorrectionModal(${metaId})" class="text-slate-400 hover:text-zkblue-700 hover:font-bold cursor-pointer transition inline-flex items-center gap-1 group" title="Clic para registrar jornada completa manualmente"><span class="font-mono">--:--</span> <i class="fa-solid fa-pen text-[9px] text-slate-300 group-hover:text-zkblue-600"></i></button>`;
            }
          }

          const borderClass = isIncomplete ? "border-b border-amber-300 font-medium text-amber-950" : "border-b border-slate-100 text-slate-700";
          return `<td class="py-2.5 px-3 ${borderClass} ${isDateOrCode ? 'font-mono' : ''} ${isHolidayCol ? 'bg-amber-50/40 font-semibold' : ''}" ${tdStyle}>${cellContent}</td>`;
        }).join("")}
      </tr>
    `);
  });

  if (lastEmp !== null && hasSummary) {
    htmlRows.push(renderSummaryRowHtml());
  }

  tbody.innerHTML = htmlRows.join("");
}

function filterReportPreview() {
  const q = document.getElementById("report-filter-search")?.value || "";
  renderReportPreviewTable(q);
}

function exportReport(format) {
  const type = document.getElementById("report-type-select").value;
  const start = document.getElementById("report-start-date").value;
  const end = document.getElementById("report-end-date").value;
  const dept = document.getElementById("report-department-select").value;
  const empId = document.getElementById("report-employee-select") ? document.getElementById("report-employee-select").value : "";

  if (!start || !end) {
    showToast("Selecciona el rango de fechas", "error");
    return;
  }

  let url = `/api/reports/export/${format}?type=${type}&start_date=${start}&end_date=${end}`;
  if (dept) url += `&department_id=${dept}`;
  if (empId) url += `&employee_id=${empId}`;
  // La cookie de sesión acompaña la descarga; el token ya no viaja en la URL
  window.open(url, "_blank");
}

// =========================================================================
// SISTEMA Y AUDITORÍA
// =========================================================================
async function loadDepartments() {
  try {
    const res = await fetchWithAuth("/api/system/departments");
    if (!res.ok) return;
    currentDepartments = await res.json();
    const selEmp = document.getElementById("emp-form-dept");
    const selRep = document.getElementById("report-department-select");

    const options = currentDepartments.map(d => `<option value="${d.id}">${escapeHtml(d.name)}</option>`).join("");
    if (selEmp) selEmp.innerHTML = `<option value="">Seleccione Departamento</option>` + options;
    if (selRep) selRep.innerHTML = `<option value="">Todos los Departamentos</option>` + options;
  } catch (err) {
    console.error(err);
  }
}

async function loadAuditLogs() {
  try {
    const res = await fetchWithAuth("/api/system/audit-logs?limit=50");
    if (!res.ok) return;
    const logs = await res.json();
    const tbody = document.getElementById("audit-logs-table-body");
    if (!logs.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="text-center py-6 text-slate-400">Sin registros de auditoría</td></tr>`;
      return;
    }
    tbody.innerHTML = logs.map(l => `
      <tr class="hover:bg-slate-50 font-mono text-[11px]">
        <td class="py-2 px-4 text-slate-500">${l.created_at}</td>
        <td class="py-2 px-4 font-bold text-slate-700">${escapeHtml(l.user)}</td>
        <td class="py-2 px-4"><span class="px-2 py-0.5 rounded font-bold bg-slate-100 text-slate-800">${escapeHtml(l.action)}</span></td>
        <td class="py-2 px-4 text-slate-600">${escapeHtml(l.entity)}</td>
        <td class="py-2 px-4 text-slate-600 font-sans">${escapeHtml(l.details || '')}</td>
      </tr>
    `).join("");
  } catch (err) {
    console.error(err);
  }
}

async function downloadBackup() {
  showToast("Generando copia de seguridad...", "info");
  try {
    const res = await fetchWithAuth("/api/system/backup/download");
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      showToast(err.detail || "Error al descargar la copia de seguridad", "error");
      return;
    }
    const blob = await res.blob();
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `backup_biocontrol_${new Date().toISOString().split("T")[0]}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(url);
    showToast("Copia de seguridad descargada exitosamente", "success");
  } catch (err) {
    showToast("Error de conexión al descargar backup", "error");
  }
}

function openRestoreModal() { openModal("restore-modal"); }

async function uploadRestoreFile(e) {
  e.preventDefault();
  const input = document.getElementById("restore-file-input");
  if (!input.files.length) return;

  const formData = new FormData();
  formData.append("file", input.files[0]);
  showToast("Restaurando datos del backup...", "info");

  try {
    const res = await fetchWithAuth("/api/system/backup/restore", { method: "POST", body: formData });
    if (!res.ok) {
      showToast("Error al restaurar", "error");
      return;
    }
    const result = await res.json();
    showToast(result.message, "success");
    closeModal("restore-modal");
    loadEmployees();
    loadDevices();
    loadDashboardStats();
  } catch (err) {
    showToast("Error de conexión al restaurar", "error");
  }
}

function populateEmployeeDropdowns() {
  const activeEmps = (currentEmployees || []).filter(e => e.is_active !== false);
  const calcSel = document.getElementById("calc-employee-id");
  if (calcSel) {
    const prev = calcSel.value;
    calcSel.innerHTML = `<option value="">Todos los Empleados Activos</option>` + 
      activeEmps.map(e => `<option value="${e.id}">${escapeHtml(e.last_name)}, ${escapeHtml(e.first_name)} (${escapeHtml(e.employee_code)})</option>`).join("");
    if (prev) calcSel.value = prev;
  }
  const repEmpSel = document.getElementById("report-employee-select");
  if (repEmpSel) {
    onReportDepartmentChange();
  }
  const rawEmpSel = document.getElementById("raw-filter-employee");
  if (rawEmpSel) {
    const prevRaw = rawEmpSel.value;
    rawEmpSel.innerHTML = `<option value="">Todos los Empleados</option>` + 
      activeEmps.map(e => `<option value="${e.id}">${escapeHtml(e.last_name)}, ${escapeHtml(e.first_name)} (${escapeHtml(e.employee_code || e.biometric_pin || 'Sin PIN')})</option>`).join("");
    if (prevRaw) rawEmpSel.value = prevRaw;
  }
}

function populateShiftDropdowns() {
  const sel = document.getElementById("assign-shift-id");
  if (sel) {
    const activeShifts = currentShifts.filter(s => s.is_active);
    sel.innerHTML = activeShifts.map(s => `<option value="${s.id}">${escapeHtml(s.name)} (${(s.entry_time || '').slice(0, 5)} - ${(s.exit_time || '').slice(0, 5)})</option>`).join("");
  }
  populateEmployeeShiftFilter();
}

// =========================================================================
// MÓDULO DE FERIADOS Y DÍAS NO LABORABLES
// =========================================================================
let currentHolidays = [];

async function loadHolidays() {
  const tbody = document.getElementById("holidays-table-body");
  const badge = document.getElementById("holidays-count-badge");
  if (!tbody) return;

  try {
    const res = await fetchWithAuth("/api/holidays");
    if (!res.ok) {
      tbody.innerHTML = `<tr><td colspan="6" class="text-center py-6 text-rose-500">Error al cargar la lista de feriados</td></tr>`;
      return;
    }
    currentHolidays = await res.json();
    if (badge) {
      badge.textContent = `${currentHolidays.length} ${currentHolidays.length === 1 ? 'feriado' : 'feriados'}`;
    }

    if (!currentHolidays.length) {
      tbody.innerHTML = `
        <tr>
          <td colspan="6" class="text-center py-10 text-slate-400">
            <div class="space-y-2">
              <i class="fa-solid fa-calendar-xmark text-3xl text-slate-300"></i>
              <p class="font-medium text-slate-500">No hay feriados oficiales registrados</p>
              <p class="text-xs text-slate-400">Haz clic en "+ Registrar Feriado" para agregar los días no laborables de ley.</p>
            </div>
          </td>
        </tr>
      `;
      return;
    }

    const daysOfWeek = ["Domingo", "Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado"];

    tbody.innerHTML = currentHolidays.map(h => {
      const parts = h.date.split("-");
      const d = new Date(parseInt(parts[0]), parseInt(parts[1]) - 1, parseInt(parts[2]));
      const dayName = daysOfWeek[d.getDay()] || "";

      return `
        <tr class="hover:bg-slate-50 transition border-b border-slate-100">
          <td class="py-3 px-4 font-mono font-bold text-slate-800 text-xs">
            <i class="fa-solid fa-calendar-day text-amber-500 mr-1.5"></i>
            ${h.date}
          </td>
          <td class="py-3 px-4 font-medium text-slate-600">${dayName}</td>
          <td class="py-3 px-4 font-semibold text-slate-900">${escapeHtml(h.name)}</td>
          <td class="py-3 px-4">
            ${h.is_recurring 
              ? `<span class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-purple-100 text-purple-700 border border-purple-200"><i class="fa-solid fa-repeat text-[10px]"></i> Anual Recurrente</span>` 
              : `<span class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-medium bg-slate-100 text-slate-600 border border-slate-200">Fecha Específica</span>`
            }
          </td>
          <td class="py-3 px-4">
            <span class="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-amber-100 text-amber-800 border border-amber-300">
              <i class="fa-solid fa-star text-[10px] text-amber-600"></i> Recargo 100% de Ley
            </span>
          </td>
          <td class="py-3 px-4 text-center">
            <div class="flex items-center justify-center gap-2">
              <button onclick='editHoliday(${JSON.stringify(h).replace(/'/g, "&apos;")})' class="p-1.5 hover:bg-amber-50 text-amber-600 rounded-lg transition" title="Editar Feriado">
                <i class="fa-solid fa-pen-to-square"></i>
              </button>
              <button onclick="deleteHoliday(${h.id}, '${escapeHtml(h.name)}')" class="p-1.5 hover:bg-rose-50 text-rose-500 rounded-lg transition" title="Eliminar Feriado">
                <i class="fa-solid fa-trash"></i>
              </button>
            </div>
          </td>
        </tr>
      `;
    }).join("");

  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="6" class="text-center py-6 text-rose-500">Error de conexión al cargar feriados</td></tr>`;
  }
}

function openHolidayModal(holiday = null) {
  const idEl = document.getElementById("holiday-form-id");
  const nameEl = document.getElementById("holiday-form-name");
  const dateEl = document.getElementById("holiday-form-date");
  const recurEl = document.getElementById("holiday-form-recurring");
  const titleEl = document.getElementById("holiday-modal-title");
  const submitBtn = document.getElementById("holiday-form-submit-btn");

  if (holiday) {
    if (idEl) idEl.value = holiday.id;
    if (nameEl) nameEl.value = holiday.name;
    if (dateEl) dateEl.value = holiday.date;
    if (recurEl) recurEl.checked = Boolean(holiday.is_recurring);
    if (titleEl) titleEl.innerHTML = `<i class="fa-solid fa-pen-to-square mr-1.5"></i> Editar Feriado Oficial`;
    if (submitBtn) submitBtn.textContent = "Guardar Cambios";
  } else {
    if (idEl) idEl.value = "";
    if (nameEl) nameEl.value = "";
    if (dateEl) dateEl.value = new Date().toISOString().slice(0, 10);
    if (recurEl) recurEl.checked = true;
    if (titleEl) titleEl.innerHTML = `<i class="fa-solid fa-calendar-plus mr-1.5"></i> Registrar Feriado Oficial`;
    if (submitBtn) submitBtn.textContent = "Guardar Feriado";
  }
  openModal("holiday-modal");
}

function editHoliday(holiday) {
  openHolidayModal(holiday);
}

async function saveHoliday(e) {
  e.preventDefault();
  const idEl = document.getElementById("holiday-form-id");
  const holidayId = idEl ? idEl.value.trim() : "";
  const isEditing = Boolean(holidayId);

  const nameVal = document.getElementById("holiday-form-name").value.trim();
  const dateVal = document.getElementById("holiday-form-date").value;
  const recurVal = document.getElementById("holiday-form-recurring").checked;

  if (!nameVal) {
    showToast("El nombre del feriado es obligatorio", "error");
    return;
  }
  if (!dateVal) {
    showToast("La fecha del feriado es obligatoria", "error");
    return;
  }

  const confirmMsg = isEditing
    ? `¿Está seguro de actualizar el feriado "${nameVal}" para la fecha ${dateVal}?\n\nAl confirmar, el sistema recalculará automáticamente las asistencias correspondientes.`
    : `¿Está seguro de registrar el feriado "${nameVal}" para la fecha ${dateVal}?\n\nLas horas laboradas en esta fecha se clasificarán automáticamente en la columna independiente "Feriado 100%".`;

  if (!confirm(confirmMsg)) return;

  const submitBtn = document.getElementById("holiday-form-submit-btn");
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.innerHTML = `<i class="fa-solid fa-circle-notch fa-spin mr-1"></i> Guardando...`;
  }

  try {
    const url = isEditing ? `/api/holidays/${holidayId}` : "/api/holidays";
    const method = isEditing ? "PUT" : "POST";
    const res = await fetchWithAuth(url, {
      method: method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: nameVal,
        date: dateVal,
        is_recurring: recurVal
      })
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Error al procesar feriado", "error");
      return;
    }

    closeModal("holiday-modal");
    showToast(isEditing ? `Feriado "${nameVal}" actualizado exitosamente.` : `Feriado "${nameVal}" registrado exitosamente.`, "success");
    await loadHolidays();
  } catch (err) {
    showToast("Error de conexión al guardar feriado", "error");
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.textContent = isEditing ? "Guardar Cambios" : "Guardar Feriado";
    }
  }
}

async function deleteHoliday(id, name) {
  if (!confirm(`¿Está seguro de eliminar el feriado "${name}"?\n\nAl eliminarlo, se revertirá el recargo del 100% por feriado para esa fecha.`)) {
    return;
  }

  try {
    const res = await fetchWithAuth(`/api/holidays/${id}`, { method: "DELETE" });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Error al eliminar feriado", "error");
      return;
    }
    showToast(`Feriado "${name}" eliminado exitosamente.`, "success");
    await loadHolidays();
  } catch (err) {
    showToast("Error de conexión al eliminar feriado", "error");
  }
}

// =========================================================================
// MÓDULO DE RESPALDOS POSTGRESQL (.backup) & AMAZON S3 & WEBHOOK
// =========================================================================

function togglePasswordVisibility(inputId) {
  const el = document.getElementById(inputId);
  if (!el) return;
  el.type = el.type === "password" ? "text" : "password";
}

async function loadBackupSettings() {
  try {
    const res = await fetchWithAuth("/api/system/backup/settings");
    if (!res.ok) return;
    const cfg = await res.json();

    const enabledCb = document.getElementById("backup-enabled-checkbox");
    const timeIn = document.getElementById("backup-schedule-time");
    const s3EnabledCb = document.getElementById("backup-s3-enabled-checkbox");
    const bucketIn = document.getElementById("backup-s3-bucket");
    const regionIn = document.getElementById("backup-s3-region");
    const prefixIn = document.getElementById("backup-s3-prefix");
    const endpointIn = document.getElementById("backup-s3-endpoint");
    const accessKeyIn = document.getElementById("backup-s3-access-key");
    const secretKeyIn = document.getElementById("backup-s3-secret-key");
    const webhookIn = document.getElementById("backup-webhook-url");
    const statusPill = document.getElementById("backup-status-pill");

    if (enabledCb) enabledCb.checked = Boolean(cfg.enabled);
    if (timeIn) timeIn.value = cfg.schedule_time || "21:00";
    if (s3EnabledCb) s3EnabledCb.checked = Boolean(cfg.s3_enabled);
    if (bucketIn) bucketIn.value = cfg.s3_bucket || "";
    if (regionIn) regionIn.value = cfg.s3_region || "us-east-1";
    if (prefixIn) prefixIn.value = cfg.s3_prefix || "backups/";
    if (endpointIn) endpointIn.value = cfg.s3_endpoint_url || "";
    if (accessKeyIn) accessKeyIn.value = cfg.s3_access_key || "";
    if (secretKeyIn) secretKeyIn.value = cfg.s3_secret_key || "";
    if (webhookIn) webhookIn.value = cfg.webhook_url || "";

    if (statusPill) {
      if (cfg.enabled) {
        statusPill.className = "px-2.5 py-0.5 rounded-full text-xs font-bold bg-emerald-50 text-emerald-700 border border-emerald-200 flex items-center gap-1.5";
        statusPill.innerHTML = `<span class="w-2 h-2 rounded-full bg-emerald-500 animate-pulse"></span> Programado: ${cfg.schedule_time || "21:00"} diaria`;
      } else {
        statusPill.className = "px-2.5 py-0.5 rounded-full text-xs font-bold bg-slate-100 text-slate-600 border border-slate-200 flex items-center gap-1.5";
        statusPill.innerHTML = `<span class="w-2 h-2 rounded-full bg-slate-400"></span> Respaldo Automático Pausado`;
      }
    }
  } catch (err) {
    console.warn("Aviso al cargar configuración de respaldo:", err);
  }
}

async function saveBackupSettings(e) {
  if (e) e.preventDefault();

  const enabled = document.getElementById("backup-enabled-checkbox")?.checked ?? true;
  const scheduleTime = document.getElementById("backup-schedule-time")?.value || "21:00";
  const s3Enabled = document.getElementById("backup-s3-enabled-checkbox")?.checked ?? false;
  const s3Bucket = document.getElementById("backup-s3-bucket")?.value.trim() || "";
  const s3Region = document.getElementById("backup-s3-region")?.value.trim() || "us-east-1";
  const s3Prefix = document.getElementById("backup-s3-prefix")?.value.trim() || "backups/";
  const s3Endpoint = document.getElementById("backup-s3-endpoint")?.value.trim() || "";
  const s3AccessKey = document.getElementById("backup-s3-access-key")?.value.trim() || "";
  const s3SecretKey = document.getElementById("backup-s3-secret-key")?.value || "";
  const webhookUrl = document.getElementById("backup-webhook-url")?.value.trim() || "";

  const submitBtn = document.getElementById("btn-save-backup-settings");
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.innerHTML = `<i class="fa-solid fa-circle-notch fa-spin mr-1"></i> Guardando...`;
  }

  try {
    const payload = {
      enabled: enabled,
      schedule_time: scheduleTime,
      s3_enabled: s3Enabled,
      s3_bucket: s3Bucket,
      s3_region: s3Region,
      s3_prefix: s3Prefix,
      s3_endpoint_url: s3Endpoint,
      s3_access_key: s3AccessKey,
      s3_secret_key: s3SecretKey,
      webhook_url: webhookUrl
    };

    const res = await fetchWithAuth("/api/system/backup/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Error al guardar configuración de respaldo", "error");
      return;
    }

    showToast(`Configuración guardada exitosamente. Respaldo diario programado a las ${scheduleTime}.`, "success");
    await loadBackupSettings();
  } catch (err) {
    showToast("Error de conexión al guardar configuración", "error");
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.innerHTML = `<i class="fa-solid fa-floppy-disk"></i> Guardar Configuración y Activar Alarma`;
    }
  }
}

async function testS3ConnectionBtn() {
  const s3Bucket = document.getElementById("backup-s3-bucket")?.value.trim();
  const s3Region = document.getElementById("backup-s3-region")?.value.trim() || "us-east-1";
  const s3Endpoint = document.getElementById("backup-s3-endpoint")?.value.trim() || "";
  const s3AccessKey = document.getElementById("backup-s3-access-key")?.value.trim() || "";
  const s3SecretKey = document.getElementById("backup-s3-secret-key")?.value || "";

  if (!s3Bucket) {
    showToast("Por favor ingresa el nombre del Bucket de S3 para probar la conexión.", "error");
    return;
  }

  const btn = document.getElementById("btn-test-s3");
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = `<i class="fa-solid fa-circle-notch fa-spin mr-1"></i> Probando AWS S3...`;
  }

  try {
    const res = await fetchWithAuth("/api/system/backup/test-s3", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        s3_bucket: s3Bucket,
        s3_region: s3Region,
        s3_endpoint_url: s3Endpoint,
        s3_access_key: s3AccessKey,
        s3_secret_key: s3SecretKey
      })
    });
    const result = await res.json();
    if (result.status === "success") {
      showToast(result.message, "success");
    } else {
      showToast(result.message || "Fallo al conectar con Amazon S3", "error");
    }
  } catch (err) {
    showToast("Error al probar la conexión con Amazon S3", "error");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = `<i class="fa-solid fa-bolt"></i> Probar Conexión S3`;
    }
  }
}

async function testWebhookBtn() {
  const webhookUrl = document.getElementById("backup-webhook-url")?.value.trim();
  if (!webhookUrl) {
    showToast("Por favor ingresa la URL de tu Webhook para probar la notificación.", "error");
    return;
  }

  const btn = document.getElementById("btn-test-webhook");
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = `<i class="fa-solid fa-circle-notch fa-spin mr-1"></i> Probando Webhook...`;
  }

  try {
    const res = await fetchWithAuth("/api/system/backup/test-webhook", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ webhook_url: webhookUrl })
    });
    const result = await res.json();
    if (res.ok && result.status !== "error") {
      showToast(`¡Éxito! Notificación enviada al Webhook (HTTP ${result.http_code || 200}).`, "success");
    } else {
      showToast(result.detail || result.message || "Fallo al enviar notificación al Webhook", "error");
    }
  } catch (err) {
    showToast("Error de conexión con la URL del Webhook", "error");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = `<i class="fa-solid fa-bell"></i> Probar Webhook`;
    }
  }
}

async function runBackupPipelineNow() {
  if (!confirm("¿Desea ejecutar ahora mismo el volcado de la base de datos (.backup), la subida a S3 y el envío de alerta al Webhook?")) {
    return;
  }

  const btn = document.getElementById("btn-run-backup-now");
  if (btn) {
    btn.disabled = true;
    btn.innerHTML = `<i class="fa-solid fa-circle-notch fa-spin mr-1"></i> Ejecutando Respaldo...`;
  }

  try {
    const res = await fetchWithAuth("/api/system/backup/run-now", {
      method: "POST"
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Error al ejecutar respaldo", "error");
      return;
    }

    showToast(`¡Éxito! Respaldo "${data.filename}" (${data.size_mb} MB) generado en ${data.duration_seconds}s.`, "success");
    await loadBackupHistory();
    await loadAuditLogs();
  } catch (err) {
    showToast("Error al ejecutar el pipeline de respaldo", "error");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = `<i class="fa-solid fa-play"></i> Ejecutar Todo Ahora`;
    }
  }
}

function downloadPgBackup() {
  showToast("Generando volcado PostgreSQL nativo comprimido (.backup)...", "info");
  window.location.href = "/api/system/backup/download-pg";
}

async function loadBackupHistory() {
  const tbody = document.getElementById("backup-history-tbody");
  if (!tbody) return;

  try {
    const res = await fetchWithAuth("/api/system/backup/history");
    if (!res.ok) return;
    const history = await res.json();

    if (!history.length) {
      tbody.innerHTML = `<tr><td colspan="4" class="text-center py-4 text-slate-400">Sin respaldos registrados aún</td></tr>`;
      return;
    }

    tbody.innerHTML = history.map(h => {
      const isSuccess = h.status === "success";
      return `
        <tr class="hover:bg-slate-50 transition border-b border-slate-100">
          <td class="py-2.5 px-3 font-mono text-slate-700 font-semibold">${h.created_at}</td>
          <td class="py-2.5 px-3 font-semibold text-slate-800">${escapeHtml(h.user)}</td>
          <td class="py-2.5 px-3 text-slate-600 text-[11px] leading-relaxed">${escapeHtml(h.details)}</td>
          <td class="py-2.5 px-3 text-center">
            ${isSuccess 
              ? `<span class="inline-flex items-center gap-1 font-bold text-[10px] px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 border border-emerald-200"><i class="fa-solid fa-check"></i> Exitoso</span>`
              : `<span class="inline-flex items-center gap-1 font-bold text-[10px] px-2 py-0.5 rounded-full bg-rose-100 text-rose-800 border border-rose-200"><i class="fa-solid fa-triangle-exclamation"></i> Error</span>`
            }
          </td>
        </tr>
      `;
    }).join("");
  } catch (err) {
    console.warn("Aviso al cargar historial de respaldos:", err);
  }
}

// =========================================================================
// MÓDULO: CONFIGURACIÓN CORPORATIVA, LOGO, FAVICON Y MEMBRETES
// =========================================================================

async function applyPublicBranding() {
  try {
    const res = await fetch("/api/settings/public");
    if (!res.ok) return;
    const data = await res.json();

    // 1. Título de la página y nombres de cabecera
    if (data.company_name) {
      document.title = `${data.company_name} — Control de Asistencia Biométrico`;
      const loginName = document.getElementById("login-company-name");
      if (loginName) loginName.textContent = data.company_name;
      const navName = document.getElementById("nav-company-name-text");
      if (navName) navName.textContent = data.company_name;
    }

    // 2. Favicon de la pestaña
    if (data.favicon_url) {
      const fav = document.getElementById("app-favicon");
      if (fav) fav.href = `${data.favicon_url}?t=${Date.now()}`;
    }

    // 3. Logotipo oficial en Navbar y Login
    const navImg = document.getElementById("nav-company-logo-img");
    const navIcon = document.getElementById("nav-company-default-icon");
    const loginImg = document.getElementById("login-company-logo-img");
    const loginIcon = document.getElementById("login-company-default-icon");

    if (data.logo_url) {
      const cacheBustUrl = `${data.logo_url}?t=${Date.now()}`;
      if (navImg && navIcon) {
        navImg.src = cacheBustUrl;
        navImg.classList.remove("hidden");
        navIcon.classList.add("hidden");
      }
      if (loginImg && loginIcon) {
        loginImg.src = cacheBustUrl;
        loginImg.classList.remove("hidden");
        loginIcon.classList.add("hidden");
      }
    } else {
      if (navImg && navIcon) {
        navImg.classList.add("hidden");
        navIcon.classList.remove("hidden");
      }
      if (loginImg && loginIcon) {
        loginImg.classList.add("hidden");
        loginIcon.classList.remove("hidden");
      }
    }
  } catch (err) {
    console.warn("Aviso al cargar branding público:", err);
  }
}

async function loadCompanySettingsForm() {
  try {
    const res = await fetchWithAuth("/api/settings");
    if (!res.ok) {
      showToast("Error al obtener la configuración corporativa", "error");
      return;
    }
    const data = await res.json();

    const nameInput = document.getElementById("setting-company-name");
    if (nameInput) nameInput.value = data.company_name || "";
    const taxInput = document.getElementById("setting-tax-id");
    if (taxInput) taxInput.value = data.tax_id || "";
    const phoneInput = document.getElementById("setting-phone");
    if (phoneInput) phoneInput.value = data.phone || "";
    const emailInput = document.getElementById("setting-email");
    if (emailInput) emailInput.value = data.email || "";
    const addressInput = document.getElementById("setting-address");
    if (addressInput) addressInput.value = data.address || "";
    const headInput = document.getElementById("setting-report-header");
    if (headInput) headInput.value = data.report_header || "";
    const footInput = document.getElementById("setting-report-footer");
    if (footInput) footInput.value = data.report_footer || "";

    const sigCheck = document.getElementById("setting-report-signatures");
    if (sigCheck) {
      sigCheck.checked = Boolean(data.report_signatures);
      toggleSignaturesConfig(sigCheck.checked);
    }
    const sig1 = document.getElementById("setting-sig1-title");
    if (sig1) sig1.value = data.signature_1_title || "Elaborado por (RRHH)";
    const sig2 = document.getElementById("setting-sig2-title");
    if (sig2) sig2.value = data.signature_2_title || "Revisado por (Jefatura)";
    const sig3 = document.getElementById("setting-sig3-title");
    if (sig3) sig3.value = data.signature_3_title || "Aprobado por (Gerencia)";

    renderLogoPreview(data.logo_url);
    renderFaviconPreview(data.favicon_url);
  } catch (err) {
    showToast("Error de conexión al cargar ajustes de empresa", "error");
  }
}

function renderLogoPreview(url) {
  const img = document.getElementById("setting-logo-img");
  const placeholder = document.getElementById("setting-logo-placeholder");
  const delBtn = document.getElementById("setting-logo-delete-btn");
  if (url) {
    if (img) {
      img.src = `${url}?t=${Date.now()}`;
      img.classList.remove("hidden");
    }
    if (placeholder) placeholder.classList.add("hidden");
    if (delBtn) delBtn.classList.remove("hidden");
  } else {
    if (img) img.classList.add("hidden");
    if (placeholder) placeholder.classList.remove("hidden");
    if (delBtn) delBtn.classList.add("hidden");
  }
}

function renderFaviconPreview(url) {
  const img = document.getElementById("setting-favicon-img");
  const placeholder = document.getElementById("setting-favicon-placeholder");
  const delBtn = document.getElementById("setting-favicon-delete-btn");
  if (url) {
    if (img) {
      img.src = `${url}?t=${Date.now()}`;
      img.classList.remove("hidden");
    }
    if (placeholder) placeholder.classList.add("hidden");
    if (delBtn) delBtn.classList.remove("hidden");
  } else {
    if (img) img.classList.add("hidden");
    if (placeholder) placeholder.classList.remove("hidden");
    if (delBtn) delBtn.classList.add("hidden");
  }
}

function toggleSignaturesConfig(checked) {
  const container = document.getElementById("signatures-titles-container");
  if (container) {
    if (checked) {
      container.classList.remove("hidden");
    } else {
      container.classList.add("hidden");
    }
  }
}

async function saveCompanySettings() {
  const nameInput = document.getElementById("setting-company-name");
  const nameVal = nameInput ? nameInput.value.trim() : "";
  if (!nameVal) {
    showToast("El Nombre Comercial / Razón Social es requerido", "error");
    return;
  }

  const payload = {
    company_name: nameVal,
    tax_id: document.getElementById("setting-tax-id")?.value.trim() || null,
    phone: document.getElementById("setting-phone")?.value.trim() || null,
    email: document.getElementById("setting-email")?.value.trim() || null,
    address: document.getElementById("setting-address")?.value.trim() || null,
    report_header: document.getElementById("setting-report-header")?.value.trim() || null,
    report_footer: document.getElementById("setting-report-footer")?.value.trim() || null,
    report_signatures: document.getElementById("setting-report-signatures")?.checked || false,
    signature_1_title: document.getElementById("setting-sig1-title")?.value.trim() || null,
    signature_2_title: document.getElementById("setting-sig2-title")?.value.trim() || null,
    signature_3_title: document.getElementById("setting-sig3-title")?.value.trim() || null
  };

  try {
    const res = await fetchWithAuth("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if (!res.ok) {
      const err = await res.json();
      showToast(err.detail || "Error al guardar la configuración", "error");
      return;
    }
    showToast("Configuración corporativa guardada exitosamente", "success");
    applyPublicBranding();
  } catch (err) {
    showToast("Error de conexión al guardar configuración", "error");
  }
}

async function uploadLogoFile(input) {
  if (!input.files || !input.files[0]) return;
  const file = input.files[0];
  const formData = new FormData();
  formData.append("file", file);

  try {
    showToast("Subiendo logotipo oficial...", "info");
    const res = await fetchWithAuth("/api/settings/upload-logo", {
      method: "POST",
      body: formData
    });
    if (!res.ok) {
      const err = await res.json();
      showToast(err.detail || "Error al subir logotipo", "error");
      return;
    }
    const data = await res.json();
    renderLogoPreview(data.logo_url);
    applyPublicBranding();
    showToast("Logotipo corporativo actualizado", "success");
  } catch (err) {
    showToast("Error al subir archivo de logotipo", "error");
  } finally {
    input.value = "";
  }
}

async function deleteCompanyLogo() {
  if (!confirm("¿Deseas eliminar el logotipo oficial y restaurar el ícono predeterminado?")) return;
  try {
    const res = await fetchWithAuth("/api/settings/logo", { method: "DELETE" });
    if (res.ok) {
      renderLogoPreview(null);
      applyPublicBranding();
      showToast("Logotipo eliminado", "info");
    }
  } catch (err) {
    showToast("Error al eliminar logotipo", "error");
  }
}

async function uploadFaviconFile(input) {
  if (!input.files || !input.files[0]) return;
  const file = input.files[0];
  const formData = new FormData();
  formData.append("file", file);

  try {
    showToast("Subiendo favicon...", "info");
    const res = await fetchWithAuth("/api/settings/upload-favicon", {
      method: "POST",
      body: formData
    });
    if (!res.ok) {
      const err = await res.json();
      showToast(err.detail || "Error al subir favicon", "error");
      return;
    }
    const data = await res.json();
    renderFaviconPreview(data.favicon_url);
    applyPublicBranding();
    showToast("Favicon actualizado exitosamente", "success");
  } catch (err) {
    showToast("Error al subir favicon", "error");
  } finally {
    input.value = "";
  }
}

async function deleteCompanyFavicon() {
  if (!confirm("¿Deseas eliminar el favicon personalizado?")) return;
  try {
    const res = await fetchWithAuth("/api/settings/favicon", { method: "DELETE" });
    if (res.ok) {
      renderFaviconPreview(null);
      applyPublicBranding();
      showToast("Favicon eliminado", "info");
    }
  } catch (err) {
    showToast("Error al eliminar favicon", "error");
  }
}


// =========================================================================
// VERSIÓN EN EJECUCIÓN
// =========================================================================
async function refreshAppVersion() {
  try {
    const res = await fetch("/api/system/version");
    if (!res.ok) return;
    const data = await res.json();
    const el = document.getElementById("app-version-text");
    if (el && data.version) el.textContent = `v${data.version}`;
    const badge = document.getElementById("app-version-badge");
    if (badge) {
      badge.title = `Versión ${data.version} en ejecución (publicada el ${data.release_date})` + (data.commit ? ` · commit ${data.commit}` : "");
    }
  } catch (e) { /* la versión del HTML sigue visible */ }
}

// Oculta botones de edición a usuarios de solo lectura (operadores) y paneles solo-admin
function applyWritePermissions() {
  const role = currentUser?.role;
  const canWrite = role === "admin" || role === "supervisor" || role === "user";
  document.querySelectorAll("[data-write-module]").forEach(el => el.classList.toggle("hidden", !canWrite));
  document.querySelectorAll("[data-admin-only]").forEach(el => el.classList.toggle("hidden", role !== "admin"));
}

async function readApiError(res, fallback) {
  try {
    const data = await res.json();
    if (Array.isArray(data.detail)) return data.detail.map(d => d.msg).join(" · ");
    return data.detail || fallback;
  } catch (e) {
    return fallback;
  }
}

// =========================================================================
// DISPOSITIVOS: APROBACIÓN DE EQUIPOS ADMS NUEVOS
// =========================================================================
async function approveDevice(id) {
  const dev = currentDevices.find(d => d.id === id);
  if (!confirm(`¿Aprobar el equipo ${dev ? dev.serial_number : id}?\n\nDesde ahora se aceptarán sus marcaciones y recibirá comandos.`)) return;
  const res = await fetchWithAuth(`/api/devices/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ is_enabled: true })
  });
  if (!res.ok) {
    showToast(await readApiError(res, "No se pudo aprobar el equipo"), "error");
    return;
  }
  showToast("Equipo aprobado. Sus marcaciones se recibirán en el próximo envío.", "success");
  loadDevices();
}

// =========================================================================
// PERMISOS Y VACACIONES
// =========================================================================
const LEAVE_TYPE_LABELS = {
  vacaciones: "Vacaciones", medico: "Médico", personal: "Personal", calamidad: "Calamidad",
  maternidad: "Maternidad", paternidad: "Paternidad", comision: "Comisión", otro: "Otro"
};
const LEAVE_STATUS_BADGES = {
  approved: '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-100 text-emerald-800">Aprobado</span>',
  pending: '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-100 text-amber-800">Pendiente</span>',
  rejected: '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-rose-100 text-rose-800">Rechazado</span>'
};

function openLeaveForm() {
  const sel = document.getElementById("leave-employee");
  if (sel) {
    const emps = (currentEmployees || []).filter(e => e.is_active);
    sel.innerHTML = emps.map(e => `<option value="${e.id}">${escapeHtml(e.last_name)}, ${escapeHtml(e.first_name)} (${escapeHtml(e.employee_code)})</option>`).join("");
  }
  const today = new Date().toISOString().split("T")[0];
  ["leave-start", "leave-end"].forEach(id => { const el = document.getElementById(id); if (el && !el.value) el.value = today; });
  document.getElementById("leave-form")?.classList.remove("hidden");
}

function closeLeaveForm() {
  document.getElementById("leave-form")?.classList.add("hidden");
}

async function saveLeave() {
  const payload = {
    employee_id: parseInt(document.getElementById("leave-employee").value, 10),
    leave_type: document.getElementById("leave-type").value,
    start_date: document.getElementById("leave-start").value,
    end_date: document.getElementById("leave-end").value,
    status: document.getElementById("leave-status").value,
    reason: document.getElementById("leave-reason").value.trim()
  };
  if (!payload.employee_id || !payload.start_date || !payload.end_date) {
    showToast("Seleccione empleado y fechas", "error");
    return;
  }
  const res = await fetchWithAuth("/api/leaves", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  if (!res.ok) {
    showToast(await readApiError(res, "No se pudo registrar el permiso"), "error");
    return;
  }
  showToast("Permiso registrado y asistencia recalculada", "success");
  document.getElementById("leave-reason").value = "";
  closeLeaveForm();
  loadLeaves();
  loadAttendanceList();
}

async function deleteLeave(id) {
  if (!confirm("¿Eliminar este permiso? La asistencia de esas fechas se recalculará.")) return;
  const res = await fetchWithAuth(`/api/leaves/${id}`, { method: "DELETE" });
  if (!res.ok) {
    showToast(await readApiError(res, "No se pudo eliminar el permiso"), "error");
    return;
  }
  showToast("Permiso eliminado", "info");
  loadLeaves();
  loadAttendanceList();
}

async function loadLeaves() {
  const tbody = document.getElementById("leaves-table-body");
  if (!tbody) return;
  const start = document.getElementById("calc-start-date")?.value || "";
  const end = document.getElementById("calc-end-date")?.value || "";
  const params = new URLSearchParams();
  if (start) params.set("start_date", start);
  if (end) params.set("end_date", end);
  try {
    const res = await fetchWithAuth(`/api/leaves?${params.toString()}`);
    if (!res.ok) return;
    const leaves = await res.json();
    if (!leaves.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="text-center py-5 text-slate-400">Sin permisos en el rango seleccionado</td></tr>`;
      return;
    }
    const role = currentUser?.role;
    const canWrite = role === "admin" || role === "supervisor" || role === "user";
    tbody.innerHTML = leaves.map(l => `
      <tr class="hover:bg-slate-50">
        <td class="py-2 px-3 font-semibold text-slate-800">${escapeHtml(l.employee_name || ("#" + l.employee_id))}</td>
        <td class="py-2 px-3">${escapeHtml(LEAVE_TYPE_LABELS[l.leave_type] || l.leave_type)}</td>
        <td class="py-2 px-3 font-mono">${escapeHtml(l.start_date)}</td>
        <td class="py-2 px-3 font-mono">${escapeHtml(l.end_date)}</td>
        <td class="py-2 px-3">${LEAVE_STATUS_BADGES[l.status] || escapeHtml(l.status)}</td>
        <td class="py-2 px-3 text-slate-500">${escapeHtml(l.reason || "")}</td>
        <td class="py-2 px-3 text-right">${canWrite ? `<button onclick="deleteLeave(${l.id})" class="text-rose-600 hover:text-rose-800" title="Eliminar"><i class="fa-solid fa-trash-can"></i></button>` : ""}</td>
      </tr>`).join("");
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="7" class="text-center py-5 text-rose-500">Error al cargar permisos</td></tr>`;
  }
}

// =========================================================================
// CIERRE DE PERÍODOS DE NÓMINA
// =========================================================================
async function loadPayrollPeriods() {
  const list = document.getElementById("periods-list");
  if (!list) return;
  try {
    const res = await fetchWithAuth("/api/attendance/periods");
    if (!res.ok) return;
    const periods = await res.json();
    if (!periods.length) {
      list.innerHTML = `<li class="p-4 text-center text-slate-400">Sin períodos cerrados</li>`;
      return;
    }
    const isAdmin = currentUser?.role === "admin";
    list.innerHTML = periods.map(p => `
      <li class="p-3 flex items-center justify-between gap-2">
        <div>
          <div class="font-semibold text-slate-800"><i class="fa-solid fa-lock text-amber-500 mr-1"></i>${escapeHtml(p.name)}</div>
          <div class="text-[11px] text-slate-500 font-mono">${escapeHtml(p.start_date)} → ${escapeHtml(p.end_date)}</div>
        </div>
        ${isAdmin ? `<button onclick="reopenPayrollPeriod(${p.id})" class="text-[11px] text-slate-500 hover:text-rose-600 font-semibold">Reabrir</button>` : ""}
      </li>`).join("");
  } catch (e) {
    list.innerHTML = `<li class="p-4 text-center text-rose-500">Error al cargar períodos</li>`;
  }
}

async function closePayrollPeriod() {
  const name = document.getElementById("period-name").value.trim();
  const start = document.getElementById("period-start").value;
  const end = document.getElementById("period-end").value;
  if (!start || !end) {
    showToast("Indique las fechas del período", "error");
    return;
  }
  if (!confirm(`¿Cerrar el período ${start} a ${end}?\n\nSus registros ya no se recalcularán ni podrán corregirse hasta reabrirlo.`)) return;
  const res = await fetchWithAuth("/api/attendance/periods", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: name || `${start} a ${end}`, start_date: start, end_date: end })
  });
  if (!res.ok) {
    showToast(await readApiError(res, "No se pudo cerrar el período"), "error");
    return;
  }
  showToast("Período de nómina cerrado", "success");
  loadPayrollPeriods();
}

async function reopenPayrollPeriod(id) {
  if (!confirm("¿Reabrir este período? Sus registros podrán volver a recalcularse.")) return;
  const res = await fetchWithAuth(`/api/attendance/periods/${id}`, { method: "DELETE" });
  if (!res.ok) {
    showToast(await readApiError(res, "No se pudo reabrir el período"), "error");
    return;
  }
  showToast("Período reabierto", "info");
  loadPayrollPeriods();
}

// =========================================================================
// RESPALDOS GUARDADOS EN EL SERVIDOR
// =========================================================================
async function loadBackupFiles() {
  const tbody = document.getElementById("backup-files-tbody");
  if (!tbody) return;
  try {
    const res = await fetchWithAuth("/api/system/backup/files");
    if (!res.ok) return;
    const files = await res.json();
    if (!files.length) {
      tbody.innerHTML = `<tr><td colspan="4" class="text-center py-4 text-slate-400">Sin respaldos guardados</td></tr>`;
      return;
    }
    tbody.innerHTML = files.map(f => `
      <tr class="hover:bg-slate-50">
        <td class="py-2 px-3 font-mono text-slate-700">${escapeHtml(f.filename)}</td>
        <td class="py-2 px-3 font-mono">${escapeHtml(f.created_at)}</td>
        <td class="py-2 px-3 text-right">${escapeHtml(String(f.size_mb))} MB</td>
        <td class="py-2 px-3 text-right"><a class="text-zkblue-600 hover:underline font-semibold" href="/api/system/backup/files/${encodeURIComponent(f.filename)}"><i class="fa-solid fa-download"></i></a></td>
      </tr>`).join("");
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="4" class="text-center py-4 text-rose-500">Error al cargar respaldos</td></tr>`;
  }
}


// =========================================================================
// v1.0.6 — Revisión de bajas y PIN reutilizados en el biométrico
// =========================================================================
let bajaReview = null;

function _fmtDT(iso) {
  if (!iso) return "-";
  return iso.replace("T", " ").substring(0, 16);
}

async function refreshBajaBadge() {
  try {
    const res = await fetchWithAuth("/api/employees/baja-review");
    if (!res.ok) return;
    bajaReview = await res.json();
    const badge = document.getElementById("baja-review-badge");
    if (badge) {
      const n = bajaReview.total_alerts || 0;
      badge.textContent = n;
      badge.classList.toggle("hidden", n === 0);
    }
  } catch (e) { /* sin permiso o sin conexión */ }
}

async function openBajaReview() {
  if (!currentDepartments || !currentDepartments.length) {
    try { const r = await fetchWithAuth("/api/system/departments"); if (r.ok) currentDepartments = await r.json(); } catch (e) {}
  }
  await refreshBajaBadge();
  renderBajaReview();
  openModal("baja-review-modal");
}

function _bajaTargetOptions(excludeId) {
  return (currentEmployees || [])
    .filter(e => e.is_active && e.id !== excludeId)
    .sort((a, b) => (a.last_name + a.first_name).localeCompare(b.last_name + b.first_name))
    .map(e => `<option value="${e.id}">${escapeHtml(e.last_name)}, ${escapeHtml(e.first_name)} — PIN ${escapeHtml(e.biometric_pin)}</option>`)
    .join("");
}


function _bajaTransferForm(e) {
  const since = (e.suggested_since || e.deactivated_at || "").substring(0, 16);
  const depts = (currentDepartments || []).map(d => `<option value="${d.id}">${escapeHtml(d.name)}</option>`).join("");
  return `
    <details class="bg-white border border-slate-200 rounded-lg">
      <summary class="cursor-pointer px-3 py-2 text-[11px] font-semibold text-zkblue-700"><i class="fa-solid fa-right-left mr-1"></i> El equipo le dio el PIN ${escapeHtml(e.biometric_pin)} a otra persona: asignárselo</summary>
      <div class="p-3 space-y-2 text-[11px]">
        <p class="text-slate-500">La ficha de ${escapeHtml(e.full_name)} pasa a archivo con su historial. El PIN ${escapeHtml(e.biometric_pin)} queda para quien lo usa hoy en el biométrico y sus marcaciones desde la fecha indicada pasan a esa persona. En el equipo no hay que volver a registrar a nadie.</p>
        <label class="flex items-center gap-2">Desde <input type="datetime-local" id="tp-since-${e.id}" value="${since}" class="px-2 py-1 border border-slate-200 rounded"></label>
        <div class="flex gap-4">
          <label class="flex items-center gap-1"><input type="radio" name="tp-mode-${e.id}" value="new" checked onchange="_tpMode(${e.id})"> Persona nueva</label>
          <label class="flex items-center gap-1"><input type="radio" name="tp-mode-${e.id}" value="existing" onchange="_tpMode(${e.id})"> Empleado ya registrado (cambia a este PIN)</label>
        </div>
        <div id="tp-new-${e.id}" class="grid sm:grid-cols-2 gap-2">
          <input id="tp-first-${e.id}" placeholder="Nombres" class="px-2 py-1.5 border border-slate-200 rounded">
          <input id="tp-last-${e.id}" placeholder="Apellidos" class="px-2 py-1.5 border border-slate-200 rounded">
          <select id="tp-dept-${e.id}" class="px-2 py-1.5 border border-slate-200 rounded bg-white"><option value="">Mismo departamento</option>${depts}</select>
          <label class="flex items-center gap-1.5"><input type="checkbox" id="tp-shifts-${e.id}" checked> Copiar sus turnos</label>
        </div>
        <div id="tp-existing-${e.id}" class="hidden">
          <select id="tp-emp-${e.id}" class="px-2 py-1.5 border border-slate-200 rounded bg-white max-w-full"><option value="">Elija el empleado</option>${_bajaTargetOptions(e.id)}</select>
          <p class="text-slate-500 mt-1">Su PIN actual queda reservado como baja, para que el sistema no lo cree como empleado nuevo.</p>
        </div>
        <button onclick="bajaTransferPin(${e.id})" class="px-3 py-1.5 bg-zkblue-600 hover:bg-zkblue-500 text-white rounded-lg font-semibold">Asignar PIN ${escapeHtml(e.biometric_pin)}</button>
      </div>
    </details>`;
}

function _tpMode(id) {
  const mode = document.querySelector(`input[name="tp-mode-${id}"]:checked`).value;
  document.getElementById(`tp-new-${id}`).classList.toggle("hidden", mode !== "new");
  document.getElementById(`tp-existing-${id}`).classList.toggle("hidden", mode !== "existing");
}

async function bajaTransferPin(id) {
  const e = [...bajaReview.reactivated, ...bajaReview.retained].find(x => x.id === id);
  const since = document.getElementById(`tp-since-${id}`).value;
  if (!since) { showToast("Indique desde cuándo", "error"); return; }
  const mode = document.querySelector(`input[name="tp-mode-${id}"]:checked`).value;
  const body = { since: since + ":00" };
  let who;
  if (mode === "new") {
    const first = document.getElementById(`tp-first-${id}`).value.trim();
    const last = document.getElementById(`tp-last-${id}`).value.trim();
    if (!first || !last) { showToast("Escriba nombres y apellidos", "error"); return; }
    const dept = document.getElementById(`tp-dept-${id}`).value;
    body.new_person = { first_name: first, last_name: last, department_id: dept ? parseInt(dept) : null };
    body.copy_shifts = document.getElementById(`tp-shifts-${id}`).checked;
    who = `${first} ${last} (nuevo)`;
  } else {
    const sel = document.getElementById(`tp-emp-${id}`);
    if (!sel.value) { showToast("Elija el empleado", "error"); return; }
    body.existing_employee_id = parseInt(sel.value);
    who = sel.options[sel.selectedIndex].text;
  }
  if (!confirm(`¿Asignar el PIN ${e.biometric_pin} a ${who}?\n\n${e.full_name} queda archivado con su historial y las marcaciones del PIN desde ${since.replace("T", " ")} pasan a ${who}.`)) return;
  const res = await fetchWithAuth(`/api/employees/baja-review/${id}/transfer-pin`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
  });
  const data = await res.json();
  if (!res.ok) { showToast(data.detail || "No se pudo asignar el PIN", "error"); return; }
  showToast(`PIN ${data.pin} asignado a ${data.employee}: ${data.moved} marcaciones pasadas` + (data.warning ? `. Aviso: ${data.warning}` : ""), data.warning ? "error" : "success");
  await loadEmployees(true);
  await openBajaReview();
}

function renderBajaReview() {
  const box = document.getElementById("baja-review-body");
  if (!box || !bajaReview) return;
  const r = bajaReview;
  const empRow = e => `<span class="font-bold text-slate-800">${escapeHtml(e.full_name)}</span>
      <span class="font-mono text-[10px] bg-slate-100 border border-slate-200 rounded px-1.5 py-0.5 ml-1">PIN ${escapeHtml(e.biometric_pin)}</span>
      ${e.department ? `<span class="text-[10px] text-slate-500 ml-1">${escapeHtml(e.department)}</span>` : ""}`;

  const reactivated = r.reactivated.length ? r.reactivated.map(e => `
    <div class="border border-amber-200 bg-amber-50/60 rounded-xl p-3 space-y-2">
      <div>${empRow(e)}</div>
      <div class="text-[11px] text-slate-600">Dado de baja el <b>${_fmtDT(e.deactivated_on)}</b>, pero hoy figura activo sin que nadie lo reactivara.
        ${e.punches.count ? `Desde entonces su PIN marcó <b>${e.punches.count}</b> veces (última: ${_fmtDT(e.punches.last)}); probablemente es otra persona.` : "Su PIN no ha marcado desde la baja."}</div>
      <div class="flex flex-wrap items-center gap-3">
        <label class="flex items-center gap-1.5 text-[11px] text-slate-700"><input type="checkbox" id="baja-dev-${e.id}" ${e.punches.count ? "" : "checked"}> Aplicar también la baja segura en el equipo</label>
        <button onclick="bajaDeactivate(${e.id})" class="px-3 py-1.5 bg-rose-600 hover:bg-rose-500 text-white rounded-lg text-[11px] font-semibold">Volver a dar de baja</button>
      </div>
      ${e.punches.count ? `<p class="text-[10px] text-rose-700"><i class="fa-solid fa-triangle-exclamation"></i> Si otra persona usa hoy este PIN en el equipo, deje desmarcada la casilla: la baja segura le borraría su huella. Mejor asígnele el PIN con la opción de abajo.</p>` : ""}
      ${_bajaTransferForm(e)}
    </div>`).join("") : `<p class="text-[11px] text-slate-400">Ninguno.</p>`;

  const retained = r.retained.length ? r.retained.map(e => `
    <div class="border border-rose-200 bg-rose-50/50 rounded-xl p-3 space-y-2">
      <div>${empRow(e)}</div>
      <div class="text-[11px] text-slate-600">De baja desde <b>${_fmtDT(e.deactivated_at)}</b>. Su PIN marcó <b>${e.punches.count}</b> veces después
        (del ${_fmtDT(e.punches.first)} al ${_fmtDT(e.punches.last)}). Esas marcaciones están retenidas: no cuentan para nadie.</div>
      <div class="flex flex-wrap items-center gap-2">
        <button onclick="bajaShowPunches(${e.id})" class="px-2.5 py-1.5 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-lg text-[11px] font-semibold">Ver marcaciones</button>
        <select id="baja-target-${e.id}" class="text-[11px] px-2 py-1.5 border border-slate-200 rounded-lg bg-white max-w-[320px]">
          <option value="">¿Quién marcó realmente?</option>${_bajaTargetOptions(e.id)}
        </select>
        <button onclick="bajaReassign(${e.id})" class="px-3 py-1.5 bg-zkblue-600 hover:bg-zkblue-500 text-white rounded-lg text-[11px] font-semibold">Pasar marcaciones</button>
      </div>
      <div id="baja-punches-${e.id}" class="hidden"></div>
      ${_bajaTransferForm(e)}
    </div>`).join("") : `<p class="text-[11px] text-slate-400">Ninguno.</p>`;

  const pending = r.pending_block.length ? `
    <div class="flex items-center justify-between mb-2">
      <label class="flex items-center gap-1.5 text-[11px] font-semibold text-slate-700"><input type="checkbox" onchange="document.querySelectorAll('.baja-pend').forEach(c=>c.checked=this.checked)"> Seleccionar todos</label>
      <button onclick="bajaApplyBlock()" class="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 text-white rounded-lg text-[11px] font-semibold">Aplicar baja segura a los seleccionados</button>
    </div>
    <div class="grid sm:grid-cols-2 gap-1.5 max-h-56 overflow-y-auto pr-1">
      ${r.pending_block.map(e => `<label class="flex items-center gap-2 text-[11px] border border-slate-200 rounded-lg px-2 py-1.5 bg-white">
        <input type="checkbox" class="baja-pend" value="${e.id}"> ${empRow(e)}</label>`).join("")}
    </div>` : `<p class="text-[11px] text-slate-400">Ninguno.</p>`;

  box.innerHTML = `
    <section class="space-y-2">
      <h5 class="font-bold text-xs text-amber-700 flex items-center gap-1.5"><i class="fa-solid fa-user-clock"></i> Reactivados por el biométrico (${r.reactivated.length})</h5>
      ${reactivated}
    </section>
    <section class="space-y-2">
      <h5 class="font-bold text-xs text-rose-700 flex items-center gap-1.5"><i class="fa-solid fa-fingerprint"></i> De baja con marcaciones posteriores — PIN reutilizado (${r.retained.length})</h5>
      ${retained}
    </section>
    <section class="space-y-2">
      <h5 class="font-bold text-xs text-slate-700 flex items-center gap-1.5"><i class="fa-solid fa-lock"></i> Bajas sin aplicar en el equipo (${r.pending_block.length})</h5>
      <p class="text-[11px] text-slate-500">Se dieron de baja antes de la v1.0.6 y su PIN quedó libre en el biométrico. La baja segura los vuelve a crear en el equipo como "BAJA - ...", sin huellas ni rostro, para que el equipo no les dé ese PIN a otras personas. Antes, confirme que nadie nuevo usa ese PIN.</p>
      ${pending}
    </section>
    <section class="space-y-2 border-t border-slate-200 pt-4">
      <h5 class="font-bold text-xs text-slate-700 flex items-center gap-1.5"><i class="fa-solid fa-satellite-dish"></i> Respuesta del biométrico</h5>
      <p class="text-[11px] text-slate-500">Muestra las órdenes enviadas al equipo para un PIN y si el equipo las ejecutó (correcto), las rechazó o aún no las recoge (pendiente).</p>
      <div class="flex items-center gap-2">
        <input id="baja-cmd-pin" placeholder="PIN" class="w-24 px-2 py-1.5 border border-slate-200 rounded text-[11px] font-mono">
        <button onclick="bajaShowCommands()" class="px-3 py-1.5 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-lg text-[11px] font-semibold">Consultar</button>
      </div>
      <div id="baja-cmd-result"></div>
    </section>`;
}

async function bajaShowCommands() {
  const pin = (document.getElementById("baja-cmd-pin").value || "").trim();
  const box = document.getElementById("baja-cmd-result");
  if (!pin) { showToast("Escriba el PIN", "error"); return; }
  box.innerHTML = `<p class="text-[11px] text-slate-400">Consultando…</p>`;
  const res = await fetchWithAuth(`/api/devices/bioaccess-commands?pin=${encodeURIComponent(pin)}&limit=20`);
  const data = await res.json();
  if (!res.ok || !data.ok) { box.innerHTML = `<p class="text-[11px] text-rose-600">${escapeHtml(data.error || data.detail || "No se pudo consultar")}</p>`; return; }
  if (!data.items.length) { box.innerHTML = `<p class="text-[11px] text-slate-400">No hay órdenes para ese PIN.</p>`; return; }
  const color = { correcto: "text-emerald-700 bg-emerald-50 border-emerald-200", rechazado: "text-rose-700 bg-rose-50 border-rose-200", pendiente: "text-amber-700 bg-amber-50 border-amber-200" };
  box.innerHTML = `<div class="max-h-60 overflow-y-auto border border-slate-200 rounded-lg divide-y text-[11px]">
    ${data.items.map(c => `<div class="px-2 py-1.5 flex items-start gap-2">
      <span class="shrink-0 px-1.5 py-0.5 rounded border font-semibold ${color[c.status]}">${c.status}${c.return_value && c.return_value !== "0" ? " (" + escapeHtml(c.return_value) + ")" : ""}</span>
      <span class="font-mono break-all text-slate-700">${escapeHtml(c.content)}</span>
      <span class="ml-auto shrink-0 text-slate-400">${_fmtDT(c.sent)}</span></div>`).join("")}
  </div>`;
}

async function bajaShowPunches(id) {
  const box = document.getElementById(`baja-punches-${id}`);
  if (!box) return;
  if (!box.classList.contains("hidden")) { box.classList.add("hidden"); return; }
  const res = await fetchWithAuth(`/api/employees/baja-review/${id}/punches`);
  const data = await res.json();
  if (!res.ok) { showToast(data.detail || "No se pudieron leer las marcaciones", "error"); return; }
  box.innerHTML = `<div class="max-h-40 overflow-y-auto border border-slate-200 rounded-lg bg-white text-[11px] font-mono divide-y">
    ${data.punches.map(p => `<div class="px-2 py-1">${_fmtDT(p.timestamp)}:${p.timestamp.substring(17, 19)} · ${p.verify_type === 1 ? "huella" : p.verify_type === 15 ? "rostro" : "verif. " + p.verify_type}</div>`).join("")}
  </div>`;
  box.classList.remove("hidden");
}

async function bajaReassign(id) {
  const sel = document.getElementById(`baja-target-${id}`);
  const target = sel ? parseInt(sel.value) : NaN;
  if (!target) { showToast("Elija quién marcó realmente", "error"); return; }
  const src = bajaReview.retained.find(x => x.id === id);
  const tgtName = sel.options[sel.selectedIndex].text;
  if (!confirm(`¿Pasar las ${src.punches.count} marcaciones del PIN ${src.biometric_pin} (${src.full_name}) a ${tgtName}?\n\nSus horas se recalculan al instante.`)) return;
  const res = await fetchWithAuth(`/api/employees/baja-review/${id}/reassign`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ target_employee_id: target })
  });
  const data = await res.json();
  if (!res.ok) { showToast(data.detail || "No se pudieron pasar las marcaciones", "error"); return; }
  showToast(`${data.moved} marcaciones pasadas a ${data.target}`, "success");
  await openBajaReview();
}

async function bajaDeactivate(id) {
  const e = bajaReview.reactivated.find(x => x.id === id);
  const onDevice = document.getElementById(`baja-dev-${id}`)?.checked || false;
  if (!confirm(`¿Dar de baja otra vez a ${e.full_name} (PIN ${e.biometric_pin}) desde el ${_fmtDT(e.deactivated_on)}?` +
      (onDevice ? "\n\nTambién se le borrarán huellas y rostro del PIN en el equipo." : "\n\nSolo en el sistema: el equipo no se toca."))) return;
  const res = await fetchWithAuth(`/api/employees/baja-review/${id}/deactivate`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ apply_on_device: onDevice })
  });
  const data = await res.json();
  if (!res.ok) { showToast(data.detail || "No se pudo dar de baja", "error"); return; }
  showToast(data.message + (data.warning ? ` Aviso: ${data.warning}` : ""), data.warning ? "error" : "success");
  await loadEmployees(true);
  await openBajaReview();
}

async function bajaApplyBlock() {
  const ids = [...document.querySelectorAll(".baja-pend:checked")].map(c => parseInt(c.value));
  if (!ids.length) { showToast("Seleccione al menos un empleado", "error"); return; }
  if (!confirm(`¿Aplicar la baja segura en el equipo a ${ids.length} empleados?\n\nSe crearán en el biométrico como "BAJA - ..." sin huellas ni rostro. Si alguien nuevo usa hoy uno de esos PIN, perderá su huella en ese PIN.`)) return;
  const res = await fetchWithAuth(`/api/employees/baja-review/apply-block`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ employee_ids: ids })
  });
  const data = await res.json();
  if (!res.ok) { showToast(data.detail || "No se pudo aplicar la baja segura", "error"); return; }
  showToast(`Baja segura enviada a ${data.applied} empleados` + (data.errors.length ? ` · ${data.errors.length} con error` : ""), data.errors.length ? "error" : "success");
  await openBajaReview();
}
